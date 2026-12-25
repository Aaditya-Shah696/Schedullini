"""PlanService — the single write path for plans.

Agent tools AND manual board edits flow through `apply_batch`:
- per-plan serialization via row lock + version bump;
- hard violations reject the whole batch (nothing applies);
- soft violations apply-with-warning;
- every applied batch becomes one PlanEvent (one diff card = one undo unit)
  with inverse ops computed at apply time;
- confirm gating by *impact* (>= CONFIRM_BATCH_SIZE courses touched, any
  clear_term, or generate over a non-empty board), enforced server-side.
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from accounts.models import Profile
from accounts.services import get_or_create_profile
from catalog.models import RequirementSet
from core import ops as O
from core.exceptions import (
    ConfirmationRequired,
    HardViolation,
    MalformedInput,
    NotFound,
    VersionConflict,
)
from core.ops import PlanOp, Violation, invert_ops
from core.terms import current_term, normalize_term, term_sort_key, terms_between
from planning.engine import (
    CatalogIndex,
    RequirementEngine,
    credit_overrides_for,
    engine_for,
)
from planning.generator import GenerationRequest, generate_plan
from planning.models import ConfirmationToken, Plan, PlanCourse, PlanEvent
from planning.validator import BoardState, apply_ops_to_state, validate_board

log = logging.getLogger(__name__)

CONFIRM_BATCH_SIZE = 3
CONFIRM_TOKEN_TTL_MINUTES = 10


# --- reads -------------------------------------------------------------------


def get_active_plan(user_id: str) -> Plan:
    plan, _ = Plan.objects.get_or_create(user_id=uuid.UUID(user_id), is_active=True)
    return plan


def board_state_for(plan: Plan, profile: Profile) -> BoardState:
    completed = {c.code: c.term for c in profile.completed_courses.all()}
    planned: dict[str, list[str]] = {}
    for pc in plan.courses.all():
        planned.setdefault(pc.term, []).append(pc.code)
    locked = {t for t in completed.values() if t}
    return BoardState(
        completed=completed,
        planned=planned,
        locked_terms=locked,
        max_credits=profile.max_credits or 18.0,
        min_credits=profile.min_credits or 12.0,
    )


def requirement_set_for(profile: Profile) -> tuple[RequirementSet, bool]:
    """Returns (requirement_set, used_fallback). `used_fallback` is True when
    the profile's catalog_year has no requirement data and the newest
    available set was substituted — surfaced via `catalog_year_note`."""
    if profile.major is None:
        raise NotFound("set your major first (profile has no major)")
    exact = RequirementSet.objects.filter(major=profile.major, catalog_year=profile.catalog_year).first()
    if exact is not None:
        return exact, False
    fallback = RequirementSet.objects.filter(major=profile.major).order_by("-catalog_year").first()
    if fallback is None:
        raise NotFound(f"no requirement data for {profile.major.name}")
    return fallback, True


def catalog_year_note(profile: Profile, req_set: RequirementSet, used_fallback: bool) -> str:
    if not used_fallback:
        return ""
    major_name = profile.major.name if profile.major else "?"
    return f"requirements: {major_name} {req_set.catalog_year} (fallback from {profile.catalog_year or 'unset'})"


def plan_payload(plan: Plan, profile: Profile, catalog: CatalogIndex | None = None) -> dict:
    """Full board state for GET /api/plan and plan_patch reconciliation."""
    catalog = catalog or CatalogIndex.from_db()
    catalog.credit_overrides = credit_overrides_for(plan, profile)
    state = board_state_for(plan, profile)

    def card(code: str) -> dict:
        info = catalog.get(code)
        return {
            "code": code,
            "title": info.title if info else code,
            "credits": catalog.credits_of(code) if info else None,
            "geneds": sorted(info.geneds) if info else [],
        }

    terms = []
    term_set = set(state.planned) | {t for t in state.completed.values() if t}
    # Render the whole enrollable horizon (empty future terms included);
    # summers only appear when they hold courses.
    if profile.start_term and profile.grad_term:
        try:
            term_set |= set(terms_between(profile.start_term, profile.grad_term))
        except MalformedInput as e:
            log.warning("profile %s has an unusable term horizon: %s", profile.user_id, e)
    all_terms = sorted(term_set, key=term_sort_key)
    completed_by_term: dict[str, list[str]] = {}
    for code, term in state.completed.items():
        if term:
            completed_by_term.setdefault(term, []).append(code)
    for term in all_terms:
        planned_codes = state.planned.get(term, [])
        completed_codes = sorted(completed_by_term.get(term, []))
        terms.append(
            {
                "term": term,
                "locked": state.is_locked(term),
                "cards": [card(c) for c in (completed_codes + planned_codes)],
                "credits": sum(catalog.credits_of(c) for c in completed_codes + planned_codes),
            }
        )
    transfer = sorted(code for code, term in state.completed.items() if not term)
    latest_undoable = plan.events.filter(undone=False).order_by("-plan_version").first()
    return {
        "plan_id": plan.pk,
        "plan_version": plan.version,
        "terms": terms,
        "transfer": [card(c) for c in transfer],
        "locked_terms": sorted({t for t in (set(state.planned) | state.locked_terms) if state.is_locked(t)}, key=term_sort_key),
        # Frontend enables a diff card's Undo only when its event_id matches
        # this (only the newest event is undoable).
        "latest_undoable_event_id": latest_undoable.pk if latest_undoable else None,
    }


# --- confirm gating ----------------------------------------------------------


def _ops_hash(payload: object) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def _needs_confirmation(ops: list[PlanOp], plan: Plan, turn_id: str = "", actor: str = "") -> bool:
    """Gate by impact, cumulative across an agent turn: union this batch's
    touched codes with every code already touched by an agent batch earlier
    in the same turn_id (prevents evading the threshold via split batches)."""
    if any(op.op == "clear_term" for op in ops):
        return True
    touched = {op.code for op in ops if op.code}
    if actor == "agent" and turn_id:
        for event in plan.events.filter(turn_id=turn_id, actor="agent"):
            touched |= {op.get("code") for op in event.ops if op.get("code")}
    return len(touched) >= CONFIRM_BATCH_SIZE


def issue_token(plan: Plan, kind: str, payload: dict, impact_summary: str, staged_diff: dict) -> None:
    # Sweep this plan's expired tokens on every issue (keeps the table
    # bounded between periodic sweep_expired cron runs).
    ConfirmationToken.objects.filter(plan=plan, expires_at__lt=timezone.now()).delete()
    token = ConfirmationToken.objects.create(
        plan=plan,
        kind=kind,
        payload_hash=_ops_hash(payload),
        payload=payload,
        expires_at=timezone.now() + timedelta(minutes=CONFIRM_TOKEN_TTL_MINUTES),
    )
    raise ConfirmationRequired(
        "confirmation required before applying this change",
        token=str(token.token),
        impact_summary=impact_summary,
        staged_diff=staged_diff,
    )


def validate_token(plan: Plan, kind: str, payload: dict, token_str: str) -> ConfirmationToken:
    """Check a token without consuming it; raises MalformedInput on any
    problem (unknown/used/expired/mismatched payload). Callers must run this
    before hard checks so a token error wins."""
    try:
        token = ConfirmationToken.objects.get(token=uuid.UUID(token_str), plan=plan, kind=kind)
    except (ConfirmationToken.DoesNotExist, ValueError):
        raise MalformedInput("unknown confirmation token")
    if token.used:
        raise MalformedInput("confirmation token already used")
    if token.expires_at < timezone.now():
        raise MalformedInput("confirmation token expired")
    if token.payload_hash != _ops_hash(payload):
        raise MalformedInput("confirmation token does not match this change")
    return token


def redeem_token(plan: Plan, kind: str, payload: dict, token_str: str) -> None:
    token = validate_token(plan, kind, payload, token_str)
    token.used = True
    token.save(update_fields=["used"])


# --- mutations ---------------------------------------------------------------


def apply_batch(
    user_id: str,
    ops: list[PlanOp],
    actor: str,
    turn_id: str = "",
    expected_version: int | None = None,
    confirm_token: str | None = None,
    engine: RequirementEngine | None = None,
    skip_confirm_gate: bool = False,
) -> dict:
    """Validate and apply one atomic batch. Returns
    {applied, plan_version, violations, diff, event_id, progress_delta} or
    raises HardViolation / ConfirmationRequired / VersionConflict.

    Not one big transaction: the gate runs in autocommit (so the token
    survives ConfirmationRequired) before the atomic apply phase, which
    re-validates everything under a row lock.
    """
    profile = get_or_create_profile(user_id)
    plan = get_active_plan(user_id)
    engine = engine or engine_for(requirement_set_for(profile)[0], plan=plan, profile=profile)

    # Pre-flight (no lock): token validity, then hard checks, then the
    # confirm gate. The atomic phase re-runs everything authoritatively.
    payload = {"ops": [op.model_dump(exclude_none=True) for op in ops]}
    gated = not skip_confirm_gate and _needs_confirmation(ops, plan, turn_id, actor)
    # A supplied token is always validated/redeemed, even if this batch
    # didn't itself need gating.
    if confirm_token:
        validate_token(plan, "apply_edits", payload, confirm_token)

    state = board_state_for(plan, profile)
    _check_hard(state, ops, engine)

    if gated and not confirm_token:
        issue_token(plan, "apply_edits", payload, summarize_ops(ops), staged_diff=payload)

    with transaction.atomic():
        plan = Plan.objects.select_for_update().get(user_id=uuid.UUID(user_id), is_active=True)
        if expected_version is not None and expected_version != plan.version:
            raise VersionConflict(
                f"plan is at version {plan.version}, you supplied {expected_version}; refetch GET /api/plan",
                current_version=plan.version,
            )
        if confirm_token:
            redeem_token(plan, "apply_edits", payload, confirm_token)

        state = board_state_for(plan, profile)
        cleared: dict[str, list[str]] = {}
        reordered: dict[int, list[str]] = {}
        prior_credits = _prior_credits_capture(plan, ops)
        new_state = _check_hard(state, ops, engine, cleared_capture=cleared, reorder_capture=reordered)
        soft = [v for v in validate_board(new_state, engine, check_requirements=False) if v.severity == "soft"]
        delta = _progress_delta(engine, state.all_taken(), new_state.all_taken())
        _write_ops(plan, ops)

        plan.version += 1
        plan.save(update_fields=["version", "updated_at"])
        event = PlanEvent.objects.create(
            plan=plan,
            actor=actor,
            turn_id=turn_id,
            ops=payload["ops"],
            inverse_ops=invert_ops(ops, cleared, reordered, prior_credits),
            violations=[v.model_dump() for v in soft],
            plan_version=plan.version,
            progress_delta=delta,
        )
    return {
        "applied": True,
        "plan_version": plan.version,
        "violations": [v.model_dump() for v in soft],
        "diff": payload["ops"],
        "event_id": event.pk,
        "progress_delta": delta,
    }


def _progress_delta(engine: RequirementEngine, before_taken, after_taken) -> dict:
    """{newly_satisfied, newly_unverified, newly_unsatisfied} key lists, by
    diffing engine coverage before/after a batch. Unverified: the countable part
    is now done, but the requirement has a rule the engine can't check."""
    before = {p.key: p.complete for p in engine.coverage(before_taken) if p.computed}
    after_coverage = [p for p in engine.coverage(after_taken) if p.computed]
    after = {p.key: p.complete for p in after_coverage}
    newly_done = [p for p in after_coverage if p.complete and not before.get(p.key, False)]
    newly_satisfied = sorted(p.key for p in newly_done if p.status == "met")
    newly_unverified = sorted(p.key for p in newly_done if p.status == "unverified")
    newly_unsatisfied = sorted(k for k, done in before.items() if done and not after.get(k, True))
    return {
        "newly_satisfied": newly_satisfied,
        "newly_unverified": newly_unverified,
        "newly_unsatisfied": newly_unsatisfied,
    }


def _check_hard(
    state,
    ops: list[PlanOp],
    engine: RequirementEngine,
    cleared_capture: dict[str, list[str]] | None = None,
    reorder_capture: dict[int, list[str]] | None = None,
    message: str = "batch rejected: hard violations",
):
    """Run op-level hard checks; raise HardViolation or return the new state."""
    new_state, hard = apply_ops_to_state(
        state, ops, cleared_capture=cleared_capture, reorder_capture=reorder_capture
    )
    for op in ops:
        if op.op in ("add", "move") and engine.catalog.get(op.code) is None:
            hard.append(Violation.hard(O.UNKNOWN_COURSE, op.code or "?", f"{op.code} is not in the catalog"))
    if hard:
        deduped: list[dict] = []
        for v in hard:
            d = v.model_dump()
            if d not in deduped:
                deduped.append(d)
        raise HardViolation(message, deduped)
    return new_state


def _write_ops(plan: Plan, ops: list[PlanOp]) -> None:
    for op in ops:
        if op.op == "add":
            position = plan.courses.filter(term=op.term).count()
            PlanCourse.objects.create(plan=plan, code=op.code, term=op.term, position=position)
        elif op.op == "remove":
            plan.courses.filter(code=op.code, term=op.term).delete()
        elif op.op == "move":
            row = plan.courses.get(code=op.code, term=op.from_term)
            row.term = op.to_term
            row.position = plan.courses.filter(term=op.to_term).count()
            row.save(update_fields=["term", "position"])
        elif op.op == "clear_term":
            plan.courses.filter(term=op.term).delete()
        elif op.op == "reorder":
            for position, code in enumerate(op.codes or []):
                plan.courses.filter(code=code, term=op.term).update(position=position)
        elif op.op == "edit_credits":
            plan.courses.filter(code=op.code, term=op.term).update(credits_override=op.credits)


def _prior_credits_capture(plan: Plan, ops: list[PlanOp]) -> dict[int, float | None]:
    """op index -> that placement's credits_override right before this batch,
    for edit_credits ops only. Needed so undo can restore it exactly."""
    out: dict[int, float | None] = {}
    for i, op in enumerate(ops):
        if op.op == "edit_credits":
            out[i] = plan.courses.filter(code=op.code, term=op.term).values_list("credits_override", flat=True).first()
    return out


@transaction.atomic
def undo_last(user_id: str, expected_version: int | None = None, event_id: int | None = None) -> dict:
    """Revert the most recent not-yet-undone batch by replaying its inverse.

    Only the newest undoable event may be undone; a stale `event_id` raises
    VersionConflict (code="not_latest"). The inverse batch is hard-checked
    against the plan's current state before anything is written, so a stale
    inverse surfaces as a HardViolation rather than a raw DB error.
    """
    plan = Plan.objects.select_for_update().get(user_id=uuid.UUID(user_id), is_active=True)
    if expected_version is not None and expected_version != plan.version:
        raise VersionConflict(
            f"plan is at version {plan.version}, you supplied {expected_version}",
            current_version=plan.version,
        )
    event = plan.events.filter(undone=False).order_by("-plan_version").first()
    if event is None:
        raise NotFound("nothing to undo")
    if event_id is not None and event.pk != event_id:
        raise VersionConflict(
            "only the most recent change can be undone",
            current_version=plan.version,
            code="not_latest",
        )

    profile = get_or_create_profile(user_id)
    engine = engine_for(requirement_set_for(profile)[0], plan=plan, profile=profile)
    inverse = [PlanOp.model_validate(o) for o in event.inverse_ops]
    state = board_state_for(plan, profile)
    _check_hard(state, inverse, engine, message="cannot undo: the plan has changed since this edit")

    _write_ops(plan, inverse)
    event.undone = True
    event.save(update_fields=["undone"])
    plan.version += 1
    plan.save(update_fields=["version", "updated_at"])
    PlanEvent.objects.create(
        plan=plan,
        actor="system",
        turn_id=event.turn_id,
        ops=event.inverse_ops,
        inverse_ops=event.ops,
        violations=[],
        plan_version=plan.version,
        undone=True,  # an undo event is itself not re-undoable via undo_last
    )
    return {"applied": True, "plan_version": plan.version, "undone_event_id": event.pk, "ops": event.inverse_ops}


def generate_into_plan(
    user_id: str,
    constraints: dict | None = None,
    confirm_token: str | None = None,
    turn_id: str = "",
    actor: str = "agent",
    expected_version: int | None = None,
) -> dict:
    """Run the generator and replace the board's unlocked terms with the result.

    Confirm-gated when the board is non-empty (destructive replace). Like
    apply_batch, the gate runs in autocommit; the apply phase is atomic under
    a row lock.

    Effective start is clamped to `current_term()` (a stale profile
    start_term may be in the past); fails loudly if that leaves the
    graduation term behind the clamped start.
    """
    profile = get_or_create_profile(user_id)
    constraints = constraints or {}
    if not profile.grad_term or not profile.start_term:
        raise MalformedInput("set the first term to plan and the graduation term before generating a plan")

    req_set, _fallback = requirement_set_for(profile)
    plan = get_active_plan(user_id)
    engine = engine_for(req_set, plan=plan, profile=profile)
    state = board_state_for(plan, profile)

    requested_start = normalize_term(constraints.get("start_term") or profile.start_term)
    grad_term = normalize_term(constraints.get("grad_term") or profile.grad_term)
    start_term = max(requested_start, current_term(), key=term_sort_key)
    if term_sort_key(grad_term) < term_sort_key(start_term):
        raise MalformedInput("graduation term has passed; update your profile")

    payload = {"constraints": constraints}
    if plan.courses.exists():
        if not confirm_token:
            issue_token(
                plan,
                "generate_plan",
                payload,
                impact_summary="Regenerating will replace every unlocked term on your board.",
                staged_diff={"replaces_terms": [t for t in state.sorted_terms() if not state.is_locked(t)]},
            )
        # Validate before running the (expensive) generator; redemption happens
        # atomically below.
        validate_token(plan, "generate_plan", payload, confirm_token)

    locked_placements = {t: list(codes) for t, codes in state.planned.items() if state.is_locked(t)}
    gen_req = GenerationRequest(
        start_term=start_term,
        grad_term=grad_term,
        completed=set(state.completed),
        max_credits=float(constraints.get("max_credits") or profile.max_credits or 18),
        min_credits=float(constraints.get("min_credits") or profile.min_credits or 12),
        include_summer=bool(constraints.get("include_summer", False)),
        total_credits=float(constraints["total_credits"]) if constraints.get("total_credits") else None,
        locked_placements=locked_placements,
    )
    result = generate_plan(engine, gen_req)

    with transaction.atomic():
        plan = Plan.objects.select_for_update().get(user_id=uuid.UUID(user_id), is_active=True)
        if expected_version is not None and expected_version != plan.version:
            raise VersionConflict(
                f"plan is at version {plan.version}, you supplied {expected_version}; refetch GET /api/plan",
                current_version=plan.version,
            )
        if plan.courses.exists() and confirm_token:
            redeem_token(plan, "generate_plan", payload, confirm_token)
        state = board_state_for(plan, profile)

        # Replace unlocked placements as one atomic batch (one event, one undo).
        ops: list[PlanOp] = []
        for term in state.sorted_terms():
            if not state.is_locked(term):
                ops.append(PlanOp(op="clear_term", term=term))
        for term, codes in result["terms"].items():
            for code in codes:
                ops.append(PlanOp(op="add", code=code, term=term))
        if not ops:
            return {"applied": False, "plan_version": plan.version, "generated": result, "violations": []}

        cleared: dict[str, list[str]] = {}
        new_state, hard = apply_ops_to_state(state, ops, cleared_capture=cleared)
        if hard:  # generator produced something structurally invalid — bug guard
            raise HardViolation("generated plan failed structural checks", [v.model_dump() for v in hard])
        soft = [v for v in validate_board(new_state, engine, check_requirements=False) if v.severity == "soft"]
        delta = _progress_delta(engine, state.all_taken(), new_state.all_taken())

        _write_ops(plan, ops)
        plan.version += 1
        plan.save(update_fields=["version", "updated_at"])
        event = PlanEvent.objects.create(
            plan=plan,
            actor=actor,
            turn_id=turn_id,
            ops=[op.model_dump(exclude_none=True) for op in ops],
            inverse_ops=invert_ops(ops, cleared),
            violations=[v.model_dump() for v in soft],
            plan_version=plan.version,
            progress_delta=delta,
        )
    return {
        "applied": True,
        "plan_version": plan.version,
        "generated": result,
        "violations": [v.model_dump() for v in soft],
        "event_id": event.pk,
        "diff": event.ops,
        "progress_delta": delta,
    }


def enrich_diff_cards(ops: list[dict], catalog: CatalogIndex) -> list[dict]:
    """Add title/credits/geneds to add/move ops so a diff renders a real
    board card without a refetch round-trip."""
    out = []
    for op in ops:
        op = dict(op)
        if op.get("op") in ("add", "move") and op.get("code"):
            info = catalog.get(op["code"])
            if info is not None:
                op["title"] = info.title
                op["credits"] = catalog.credits_of(op["code"])
                op["geneds"] = sorted(info.geneds)
        out.append(op)
    return out


def summarize_ops(ops: list[PlanOp]) -> str:
    adds = sum(1 for o in ops if o.op == "add")
    removes = sum(1 for o in ops if o.op == "remove")
    moves = sum(1 for o in ops if o.op == "move")
    clears = [o.term for o in ops if o.op == "clear_term"]
    parts = []
    if adds:
        parts.append(f"add {adds} course(s)")
    if removes:
        parts.append(f"remove {removes} course(s)")
    if moves:
        parts.append(f"move {moves} course(s)")
    if clears:
        parts.append("clear " + ", ".join(clears))
    return "This change will " + ", ".join(parts) + "."
