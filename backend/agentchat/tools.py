"""The agent's tool catalog.

Plain sync functions using the ORM. Per-turn state (user, plan, engine,
SSE emit) rides a ContextVar set by AgentRunner.

Docstrings state WHEN to call each tool — read tools cap list lengths to
control result size.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass, field

from django.conf import settings

from accounts.models import Profile
from accounts.services import profile_dict
from agentchat.providers.base import tool
from catalog.models import Major
from core.exceptions import (
    ConfirmationRequired,
    HardViolation,
    MalformedInput,
    SchedulliniError,
)
from core.ops import parse_ops
from core.terms import grad_term_from_date, normalize_term
from planning import services
from planning.engine import RequirementEngine, degree_status
from planning.validator import apply_ops_to_state, validate_board


@dataclass
class ToolContext:
    user_id: str
    turn_id: str
    emit: Callable[[str, dict], None]  # (sse_type, data) -> None
    engine: RequirementEngine
    highlights: list[dict] = field(default_factory=list)
    catalog_year_note: str = ""  # set when the profile's catalog_year fell back

    @property
    def profile(self) -> Profile:
        return Profile.objects.select_related("major").get(user_id=self.user_id)


_current: ContextVar[ToolContext | None] = ContextVar("schedullini_tool_context", default=None)


def set_tool_context(ctx: ToolContext) -> None:
    _current.set(ctx)


def ctx() -> ToolContext:
    c = _current.get()
    if c is None:
        raise RuntimeError("ToolContext not set — tools must run inside AgentRunner")
    return c


def _dump(data: object) -> str:
    """JSON-encode a tool result, capped at TOOL_RESULT_MAX_CHARS.

    Over cap: shrink list-valued fields and re-serialize (never slice the
    encoded string — that can produce invalid JSON). Falls back to a
    minimal error shape if nothing is left to shrink.
    """
    cap = settings.TOOL_RESULT_MAX_CHARS
    text = json.dumps(data, ensure_ascii=False, default=str)
    if len(text) <= cap or not isinstance(data, dict):
        return text if len(text) <= cap else json.dumps({"error": "result_too_large", "truncated": True})

    shrunk = dict(data)
    shrunk["truncated"] = True
    list_keys = [k for k, v in shrunk.items() if isinstance(v, list)]
    for _ in range(20):
        text = json.dumps(shrunk, ensure_ascii=False, default=str)
        if len(text) <= cap:
            return text
        shrank_any = False
        for k in list_keys:
            v = shrunk[k]
            if v:
                shrunk[k] = v[: len(v) // 2]
                shrank_any = True
        if not shrank_any:
            break
    return json.dumps({"error": "result_too_large", "truncated": True})


def _error(e: SchedulliniError) -> str:
    return _dump(e.to_dict())


# --- read tools ---------------------------------------------------------------


@tool
def search_courses(
    query: str = "",
    subject: str = "",
    gened_category: str = "",
    min_credits: float = 0,
    max_credits: float = 0,
    level: int = 0,
    offered_term: str = "",
    min_avg_gpa: float = 0,
    sort: str = "relevance",
    limit: int = 10,
) -> str:
    """Search the course catalog. Call when the student asks to find, browse, or
    compare courses ("find me an easier gened", "what 400-level CS courses are
    there?"). Not needed for a course you already know the code of — use
    get_course.

    Args:
        query: Free-text match on code or title.
        subject: Subject filter, e.g. "CS".
        gened_category: One of comp_1, adv_comp, humanities_arts,
            natural_sci_tech, social_behavioral, non_western_culture,
            us_minority_culture, western_comp_culture, quantitative_reasoning.
        min_credits: Only courses with at least this many credits.
        max_credits: Only courses with at most this many credits (0 = no cap).
        level: Course level filter (100, 200, 300, 400, 500).
        offered_term: Only courses typically offered in this term's season,
            e.g. "Spring 2027".
        min_avg_gpa: Only courses with average GPA at or above this.
        sort: "relevance", "easiest" (highest avg GPA first),
            "fewest_prereqs", or "level".
        limit: Max results (capped at 20).
    """
    from django.db.models import F, Q

    from catalog.models import Course
    from catalog.serializers import course_summary

    qs = Course.objects.select_related("grades").prefetch_related("geneds__category")
    if query:
        qs = qs.filter(Q(code__icontains=query) | Q(title__icontains=query))
    if subject:
        qs = qs.filter(subject=subject.strip().upper())
    if gened_category:
        qs = qs.filter(geneds__category__key=gened_category.strip())
    if level:
        qs = qs.filter(number__gte=level, number__lt=level + 100)
    if min_credits:
        qs = qs.filter(credits__gte=min_credits)
    if max_credits:
        qs = qs.filter(credits__lte=max_credits)
    if min_avg_gpa:
        qs = qs.filter(grades__avg_gpa__gte=min_avg_gpa)
    if offered_term:
        try:
            season = normalize_term(offered_term).split()[0].lower()
        except SchedulliniError as e:
            return _error(e)
        # NULL (unset) counts as unknown, not excluded — exclude(key=False)
        # would wrongly drop NULLs too; use a positive OR instead.
        season_key = f"typically_offered__{season}"
        qs = qs.filter(Q(**{f"{season_key}__isnull": True}) | Q(**{season_key: True}))
    qs = qs.distinct()

    total_matched = qs.count()
    if sort == "easiest":
        qs = qs.order_by(F("grades__avg_gpa").desc(nulls_last=True), "code")
    elif sort == "fewest_prereqs":
        # JSON list length isn't portably sortable in DB — sort in Python.
        rows = sorted(qs[:200], key=lambda c: (len(c.prereqs or []), c.number))
        limit = max(1, min(limit, 20))
        return _dump({"results": [course_summary(c) for c in rows[:limit]], "total_matched": total_matched})
    elif sort == "level":
        qs = qs.order_by("number", "code")

    limit = max(1, min(limit, 20))
    rows = list(qs[:limit])
    return _dump({"results": [course_summary(c) for c in rows], "total_matched": total_matched})


@tool
def get_course(code: str) -> str:
    """Full detail for one course: description, parsed prerequisite groups, raw
    prerequisite prose (unenforceable rules), corequisites, gened categories,
    offering pattern, average GPA. Call before recommending or placing a course
    you haven't looked at this conversation.

    Args:
        code: Course code, e.g. "CS 374".
    """
    from catalog.models import Course
    from catalog.serializers import course_detail

    normalized = " ".join(code.upper().split())
    obj = (
        Course.objects.select_related("grades").prefetch_related("geneds__category").filter(code=normalized).first()
    )
    if obj is None:
        return _dump({"error": "not_found", "message": f"{normalized} is not in the catalog"})
    return _dump(course_detail(obj))


@tool
def find_courses_for_requirement(requirement: str, only_prereqs_met: bool = True, limit: int = 10) -> str:
    """Ranked candidate courses that would fill one degree requirement. Call
    when the student asks what to take for a requirement ("what can I take for
    my social science gened?", "which tech electives are open to me?").

    Args:
        requirement: Requirement key from get_degree_progress (e.g.
            "cs_tech_electives", "social_behavioral").
        only_prereqs_met: If true (default), filter to courses whose enforceable
            prerequisites the student already satisfies.
        limit: Max candidates (capped at 15).
    """
    c = ctx()
    profile = c.profile
    plan = services.get_active_plan(c.user_id)
    state = services.board_state_for(plan, profile)
    taken = state.all_taken()

    req = next((r for r in c.engine.requirements if r.key == requirement), None)
    if req is None:
        keys = [r.key for r in c.engine.requirements]
        return _dump({"candidates": [], "note": f"unknown requirement key {requirement!r}; known keys: {keys}"})

    candidates = c.engine.candidates_for(requirement, taken)
    if not candidates:
        progress = next((p for p in c.engine.coverage(taken) if p.key == requirement), None)
        if progress is not None and progress.status == "unverified":
            return _dump({"candidates": [], "note": f"{req.label} can't be fully checked here. {req.unmodeled}"})
        if progress is not None and progress.complete:
            return _dump({"candidates": [], "note": f"{req.label} is already complete; no further candidates needed"})
        return _dump({"candidates": [], "note": f"no catalog candidates found for {req.label}"})
    if only_prereqs_met:
        # Planned (not just completed) prereqs count too.
        candidates = [code for code in candidates if c.engine.prereqs_met(code, taken)]
    ranked = sorted(
        candidates,
        key=lambda code: (
            -((c.engine.catalog.get(code).avg_gpa or 0) if c.engine.catalog.get(code) else 0),
            code,
        ),
    )[: max(1, min(limit, 15))]
    out = []
    for code in ranked:
        info = c.engine.catalog.get(code)
        if info:
            out.append(
                {
                    "code": code,
                    "title": info.title,
                    "credits": info.credits,
                    "avg_gpa": round(info.avg_gpa, 2) if info.avg_gpa else None,
                    "prereq_note": info.prereq_text or None,
                }
            )
    return _dump({"requirement": requirement, "candidates": out})


@tool
def get_degree_progress() -> str:
    """Per-requirement degree progress: what's satisfied, what remains, how many
    catalog candidates could fill each gap, plus unmodeled advisory notes. A
    status of "unverified" means the system can't confirm it: say what the
    student must check, never that the requirement or degree is complete. Call
    for "am I on track?", "what do I still need?", or before generating or
    heavily editing a plan.
    """
    c = ctx()
    profile = c.profile
    plan = services.get_active_plan(c.user_id)
    state = services.board_state_for(plan, profile)
    coverage = c.engine.coverage(state.all_taken())
    credits = c.engine.total_taken_credits(state.all_taken())
    out = {
        "degree_status": degree_status(coverage, credits, c.engine.req_set.total_credits),
        "total_credits_planned_or_earned": credits,
        "required_credits": c.engine.req_set.total_credits,
        "requirements": [p.to_dict() for p in coverage],
    }
    if c.catalog_year_note:
        out["catalog_year_note"] = c.catalog_year_note
    return _dump(out)


@tool
def get_plan() -> str:
    """The exact current board state with plan_version. The turn's <context>
    block already contains this — call ONLY as a mid-turn refresh after your own
    mutation, never as an opening move.
    """
    c = ctx()
    profile = c.profile
    plan = services.get_active_plan(c.user_id)
    return _dump(services.plan_payload(plan, profile, catalog=c.engine.catalog))


@tool
def validate_plan(changes: list[dict] | None = None) -> str:
    """Deterministic validation verdict. Without `changes`: validate the current
    plan (including requirement gaps). With `changes`: validate the hypothetical
    plan-plus-changes WITHOUT mutating anything — call this to answer "what
    would happen if..." or to pre-check a swap before proposing it.

    Args:
        changes: Optional list of ops, each
            {"op": "add"|"remove"|"move"|"clear_term", "code"?: str,
             "term"?: str, "from_term"?: str, "to_term"?: str}.
    """
    c = ctx()
    profile = c.profile
    plan = services.get_active_plan(c.user_id)
    state = services.board_state_for(plan, profile)
    hard: list = []
    if changes:
        try:
            ops = parse_ops(changes)
        except MalformedInput as e:
            return _error(e)
        state, hard = apply_ops_to_state(state, ops)
    violations = validate_board(state, c.engine, check_requirements=True)
    all_v = [v.model_dump() for v in hard] + [v.model_dump() for v in violations]
    return _dump({"hypothetical": bool(changes), "violations": all_v, "violation_count": len(all_v)})


# --- mutate tools -------------------------------------------------------------


@tool
def apply_edits(ops: list[dict], confirm_token: str = "") -> str:
    """Apply an atomic batch of plan edits: ONE call per user request, however
    many courses it touches (one validation, one diff card, one undo unit).
    Hard violations reject the whole batch; soft violations apply and are
    returned — narrate them per the violation etiquette. Batches touching >= 3
    courses or clearing a term require confirmation: the first call returns
    requires_confirmation + a token the user must approve in the UI; re-call
    with confirm_token after they accept.

    Args:
        ops: List of ops, each {"op": "add"|"remove"|"move"|"clear_term"|
            "edit_credits", "code"?: str, "term"?: str, "from_term"?: str,
            "to_term"?: str, "credits"?: number}. Terms look like "Fall 2026".
            edit_credits corrects the credit-hours of an already-planned
            variable-credit course (e.g. Special Topics) — use it only for a
            currently PLANNED course; for an already-COMPLETED one, use
            edit_completed_course_credits instead.
        confirm_token: Token from a prior requires_confirmation response,
            after the user accepted.
    """
    c = ctx()
    try:
        parsed = parse_ops(ops)
        result = services.apply_batch(
            c.user_id,
            parsed,
            actor="agent",
            turn_id=c.turn_id,
            confirm_token=confirm_token or None,
            engine=c.engine,
        )
    except ConfirmationRequired as e:
        # Token goes to the UI, not the model — gating can't rely on the model.
        c.emit("confirm_request", e.to_dict())
        return _dump(e.to_model_dict())
    except (HardViolation, MalformedInput, SchedulliniError) as e:
        return _error(e)
    diff = services.enrich_diff_cards(result["diff"], c.engine.catalog)
    c.emit(
        "plan_patch",
        {"plan_version": result["plan_version"], "ops": diff, "violations": result["violations"],
         "event_id": result["event_id"], "actor": "agent"},
    )
    result["diff"] = diff
    return _dump(result)


@tool
def generate_plan(constraints: dict | None = None, confirm_token: str = "") -> str:
    """Generate a full schedule from the student's profile and remaining
    requirements, replacing all unlocked terms. Call when the student asks for
    a plan from scratch or a full replan. Requires profile start_term and
    grad_term. Confirm-gated when the board already has courses.

    Args:
        constraints: Optional overrides: {"max_credits": number,
            "include_summer": bool, "start_term": "Fall 2026",
            "grad_term": "Spring 2028"}.
        confirm_token: Token from a prior requires_confirmation response.
    """
    c = ctx()
    try:
        result = services.generate_into_plan(
            c.user_id,
            constraints=constraints or {},
            confirm_token=confirm_token or None,
            turn_id=c.turn_id,
            actor="agent",
        )
    except ConfirmationRequired as e:
        c.emit("confirm_request", e.to_dict())
        return _dump(e.to_model_dict())
    except (HardViolation, MalformedInput, SchedulliniError) as e:
        return _error(e)
    if result.get("applied"):
        diff = services.enrich_diff_cards(result["diff"], c.engine.catalog)
        result["diff"] = diff
        c.emit(
            "plan_patch",
            {"plan_version": result["plan_version"], "ops": diff, "violations": result["violations"],
             "event_id": result["event_id"], "actor": "agent"},
        )
    summary = {
        "applied": result.get("applied"),
        "plan_version": result.get("plan_version"),
        "engine": result["generated"]["engine"],
        "terms": result["generated"]["terms"],
        "suggestions": result["generated"]["suggestions"],
        "infeasible": result["generated"]["infeasible"],
        # Structured so the model can't miss a shortfall (prompt rule 3);
        # the same facts also appear as prose in `suggestions`.
        "credits_short": result["generated"].get("credits_short", 0),
        "unplaced": result["generated"].get("unplaced", []),
        "violations": result.get("violations", []),
    }
    return _dump(summary)


@tool
def update_student_profile(
    major: str = "",
    catalog_year: str = "",
    grad_term: str = "",
    start_term: str = "",
    max_credits: float = 0,
) -> str:
    """Update the student's profile. Call during onboarding or whenever the
    student states/changes their major, catalog year, start term, graduation
    target, or per-term credit ceiling. A major or catalog-year change triggers
    a degree-progress recompute — narrate what changed for them.

    Args:
        major: Exact major name, e.g. "Computer Science".
        catalog_year: e.g. "2024".
        grad_term: "Spring 2028" or a date like "2028-05".
        start_term: First planned (not completed) term, e.g. "Fall 2025".
        max_credits: Per-term credit ceiling (12-21).
    """
    c = ctx()
    profile = c.profile
    changed: dict[str, str] = {}
    try:
        if major:
            # Only majors with requirement data are offerable here.
            obj = Major.objects.filter(name__iexact=major.strip(), active=True).first()
            if obj is None:
                options = list(Major.objects.filter(active=True).values_list("name", flat=True)[:25])
                return _dump({"error": "unknown_major", "known_majors": options})
            profile.major = obj
            changed["major"] = obj.name
        if catalog_year:
            profile.catalog_year = catalog_year.strip()
            changed["catalog_year"] = profile.catalog_year
        if grad_term:
            profile.grad_term = grad_term_from_date(grad_term)
            changed["grad_term"] = profile.grad_term
        if start_term:
            profile.start_term = normalize_term(start_term)
            changed["start_term"] = profile.start_term
        if max_credits:
            if not 6 <= max_credits <= 24:
                raise MalformedInput("max_credits must be between 6 and 24")
            profile.max_credits = float(max_credits)
            changed["max_credits"] = f"{max_credits:g}"
    except SchedulliniError as e:
        return _error(e)
    if not changed:
        return _dump({"updated": {}, "note": "nothing to change"})
    profile.save()
    return _dump({"updated": changed, "profile": profile_dict(profile)})


@tool
def get_transcript_draft(transcript_id: str) -> str:
    """Fetch a parsed transcript's staged courses so you can show the student
    what will be recorded before confirming. Call after the student mentions
    an uploaded transcript (the UI message says they uploaded transcript
    <id>). Never call confirm_transcript without showing this draft first —
    the student must see and agree to the staged list.

    Args:
        transcript_id: The transcript id from the upload.
    """
    from catalog.models import Course
    from transcripts.services import get_transcript

    c = ctx()
    try:
        transcript = get_transcript(c.user_id, transcript_id)
    except SchedulliniError as e:
        return _error(e)
    if transcript.status == "failed":
        return _dump({"status": "failed", "error": transcript.error})

    draft = transcript.parsed or {}
    terms = draft.get("terms", {})
    all_codes = {code for codes in terms.values() for code in codes}
    known = set(Course.objects.filter(code__in=all_codes).values_list("code", flat=True))
    annotated_terms = {
        term: [{"code": code, "known": code in known} for code in codes] for term, codes in terms.items()
    }
    return _dump(
        {
            "status": transcript.status,
            "terms": annotated_terms,
            "unknown_codes": draft.get("unknown_codes", []),
            "warnings": draft.get("warnings", []),
        }
    )


@tool
def confirm_transcript(transcript_id: str, courses: dict, confirm_token: str = "") -> str:
    """Record a transcript's staged courses as completed courses on the
    student's profile — ONLY after showing get_transcript_draft's output and
    the student agreeing. Gated exactly like apply_edits/generate_plan: the
    first call stages a confirmation card listing exactly what will be
    written; re-call with confirm_token after the student accepts. NOTHING
    is written until this is confirmed — parsing never writes course
    records directly.

    Args:
        transcript_id: The transcript id.
        courses: {"Fall 2024": ["CS 124", ...], "": ["transfer codes"]} — the
            (possibly student-corrected) course list to record. Use the
            draft from get_transcript_draft unless the student corrected it.
        confirm_token: Token from a prior requires_confirmation response.
    """
    from transcripts.services import confirm_transcript as write_confirmed_transcript
    from transcripts.services import get_transcript

    c = ctx()
    try:
        get_transcript(c.user_id, transcript_id)  # 404s loudly if not this user's
    except SchedulliniError as e:
        return _error(e)

    plan = services.get_active_plan(c.user_id)
    payload = {"transcript_id": transcript_id, "courses": courses}
    course_count = sum(len(v) for v in courses.values())
    try:
        if not confirm_token:
            services.issue_token(
                plan,
                "transcript_confirm",
                payload,
                impact_summary=f"This will record {course_count} completed course(s) from the transcript.",
                staged_diff=payload,
            )
        services.redeem_token(plan, "transcript_confirm", payload, confirm_token)
    except ConfirmationRequired as e:
        c.emit("confirm_request", e.to_dict())
        return _dump(e.to_model_dict())
    except SchedulliniError as e:
        return _error(e)

    try:
        result = write_confirmed_transcript(c.user_id, transcript_id, terms=courses)
    except SchedulliniError as e:
        return _error(e)
    return _dump(result)


@tool
def edit_completed_course_credits(code: str, credits: float | None = None) -> str:
    """Correct the credit-hours recorded for an already-COMPLETED
    variable-credit course (e.g. Special Topics, Individual Study) when the
    student says the catalog's generic value is wrong for what they actually
    took. No confirmation needed — this corrects a fact, it doesn't move or
    remove anything. For a currently PLANNED (not yet completed) course, use
    apply_edits's edit_credits op instead.

    Args:
        code: The course code, e.g. "CS 498".
        credits: The actual credit-hours earned. Omit to clear a previous
            correction and fall back to the catalog's value.
    """
    c = ctx()
    from accounts.services import set_completed_course_credits

    try:
        set_completed_course_credits(c.user_id, code, credits)
    except SchedulliniError as e:
        return _error(e)
    return _dump({"code": code, "credits": credits})


@tool
def remember_preference(key: str, value: str, why: str) -> str:
    """Persist a durable student preference that should shape future planning
    ("max_credits_comfort": "16", "no_morning_classes": "true"). Call when the
    student expresses a lasting preference, not a one-off request. Preferences
    are injected into every future turn's <context>.

    Args:
        key: Short snake_case name.
        value: The preference value as a string.
        why: One sentence on why the student wants this (shown to future turns).
    """
    c = ctx()
    profile = c.profile
    key, value, why = key.strip(), value.strip(), why.strip()
    try:
        for field_name, field_value in (("key", key), ("value", value), ("why", why)):
            if "<" in field_value or ">" in field_value:
                raise MalformedInput(f"preference {field_name} may not contain '<' or '>'")
            if len(field_value) > 200:
                raise MalformedInput(f"preference {field_name} is too long (max 200 chars)")
        if not key:
            raise MalformedInput("preference key must not be empty")
    except SchedulliniError as e:
        return _error(e)
    prefs = dict(profile.preferences or {})
    prefs[key] = {"value": value, "why": why}
    profile.preferences = prefs
    profile.save(update_fields=["preferences", "updated_at"])
    return _dump({"remembered": {key: prefs[key]}})


# --- UI tool ------------------------------------------------------------------


@tool
def highlight_courses(codes: list[str], style: str = "info", note: str = "") -> str:
    """Visually highlight courses on the student's board while you talk about
    them. Purely cosmetic — no plan mutation. Call when pointing the student at
    specific cards ("these three are your remaining core").

    Args:
        codes: Course codes to highlight.
        style: "info" (blue), "warn" (amber), or "success" (green).
        note: Optional short label shown with the highlight.
    """
    c = ctx()
    payload = {
        "codes": [" ".join(x.upper().split()) for x in codes][:20],
        "style": style if style in ("info", "warn", "success") else "info",
        "note": note[:120],
    }
    c.highlights.append(payload)
    c.emit("highlight", payload)
    return _dump({"highlighted": payload["codes"]})


ALL_TOOLS = [
    search_courses,
    get_course,
    find_courses_for_requirement,
    get_degree_progress,
    get_plan,
    validate_plan,
    apply_edits,
    generate_plan,
    update_student_profile,
    remember_preference,
    highlight_courses,
    get_transcript_draft,
    confirm_transcript,
    edit_completed_course_credits,
]
# Name-sorted for a deterministic, cache-stable tool prefix.
ALL_TOOLS.sort(key=lambda t: getattr(t, "name", getattr(t, "__name__", str(t))))
