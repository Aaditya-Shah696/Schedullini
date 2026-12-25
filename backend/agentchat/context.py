"""Per-turn <context> block, injected into the latest user turn.

Answers "am I on track?"/"what's in my fall?" without extra tool calls.
Works on every model (unlike mid-thread role:"system", Opus-4.8-only).
"""

from __future__ import annotations

import json

from accounts.models import Profile
from core.terms import current_term, term_sort_key
from planning.engine import RequirementEngine
from planning.models import Plan, PlanEvent
from planning.validator import BoardState

_MAX_LISTED = 20  # cap remaining_core entries; "+N more" beyond this


def _escape_angle_brackets(value):
    if isinstance(value, str):
        return value.replace("<", "‹").replace(">", "›")  # ‹ › — visually similar, structurally inert
    return value


def _truncated(items: list[str], limit: int = _MAX_LISTED) -> str:
    if len(items) <= limit:
        return ", ".join(items)
    return ", ".join(items[:limit]) + f", +{len(items) - limit} more"


def _summarize_op(op: dict) -> str:
    """Mirrors frontend utils/opSummary.ts summarizeOp — keep in sync."""
    kind = op.get("op")
    if kind == "clear_term":
        return f"cleared {op.get('term')}"
    if kind == "move":
        return f"{op.get('code')}: {op.get('from_term')} -> {op.get('to_term')}"
    if kind == "reorder":
        return f"reordered {op.get('term')} ({', '.join(op.get('codes') or [])})"
    return f"{kind} {op.get('code')} ({op.get('term')})"


def build_context_block(
    profile: Profile,
    plan: Plan,
    state: BoardState,
    engine: RequirementEngine,
    catalog_year_note: str = "",
    recent_manual_edits: list[PlanEvent] = (),
) -> str:
    catalog = engine.catalog
    lines: list[str] = ["<context>"]
    lines.append(
        "student: "
        f"major={profile.major.name if profile.major else 'NOT SET'}; "
        f"catalog_year={profile.catalog_year or 'NOT SET'}; "
        f"start_term={profile.start_term or 'NOT SET'}; "
        f"grad_term={profile.grad_term or 'NOT SET'}; "
        f"max_credits_per_term={profile.max_credits:g}"
    )
    if catalog_year_note:
        # Present only on catalog-year fallback; agent must mention it.
        lines.append(catalog_year_note)
    prefs = profile.preferences or {}
    if prefs:
        # Defense-in-depth: escape angle brackets so a stored value can't
        # break out of the <context> block.
        flat = {
            _escape_angle_brackets(k): _escape_angle_brackets(v.get("value", v) if isinstance(v, dict) else v)
            for k, v in prefs.items()
        }
        lines.append(f"preferences: {json.dumps(flat, ensure_ascii=True, sort_keys=True)}")
    completed = list(state.completed)
    lines.append(f"completed_courses: {len(completed)} on record")
    lines.append(f"today_term: {current_term()}")
    lines.append(f"plan_version: {plan.version}")
    if state.planned:
        lines.append("board:")
        for term in sorted(state.planned, key=term_sort_key):
            codes = state.planned[term]
            credits = sum(catalog.credits_of(c) for c in codes)
            locked = " (locked)" if term in state.locked_terms else ""
            lines.append(f"  {term}{locked}: {', '.join(codes) if codes else '(empty)'} [{credits:g} cr]")
    else:
        lines.append("board: empty — no courses planned yet")

    # Manual board edits since the thread's last turn (actor="user" only).
    if recent_manual_edits:
        summaries = [_summarize_op(op) for e in recent_manual_edits for op in e.ops]
        lines.append(f"recent_manual_edits: {'; '.join(summaries)}")

    # Inline remaining core/gened gaps to avoid extra tool round-trips.
    coverage = engine.coverage(state.all_taken())
    remaining_core: list[str] = []
    gened_gaps: list[str] = []
    for p in coverage:
        if not p.computed or p.complete:
            continue
        if p.kind == "course_list" and p.remaining_n < len(p.remaining_courses):
            options = " / ".join(entry["code"] for entry in p.remaining_courses)
            remaining_core.append(f"{p.remaining_n} of ({options})")
        elif p.kind == "course_list":
            for entry in p.remaining_courses:
                credits = entry.get("credits")
                remaining_core.append(f"{entry['code']} ({credits:g})" if credits else entry["code"])
        elif p.kind == "gened_category":
            gened_gaps.append(f"{p.label}: needs {p.remaining_n}")
    if remaining_core:
        lines.append(f"remaining_core: {_truncated(remaining_core)}")
    if gened_gaps:
        lines.append(f"gened_gaps: {_truncated(gened_gaps)}")
    unverified = [p.label for p in coverage if p.status == "unverified"]
    if unverified:
        lines.append(f"cannot_verify: {_truncated(unverified)}")

    lines.append("</context>")
    return "\n".join(lines)
