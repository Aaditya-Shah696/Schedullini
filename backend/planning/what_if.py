"""What-if replanning: a failed course, a term away, a lighter load.

Starts from the student's own board (finishing it first if it's incomplete)
and finds the earliest graduation that still fits every course, moving as few
courses as possible. Nothing is saved.

Two assumptions, both told to the student: a failed course is retaken rather
than swapped, and only fall and spring terms are added.
"""

from __future__ import annotations

from dataclasses import dataclass

from accounts.services import get_or_create_profile
from core import ops
from core.exceptions import MalformedInput
from core.terms import Term, current_term, normalize_term, term_sort_key, terms_between
from planning import cpsat, services
from planning.engine import RequirementEngine, degree_status, engine_for
from planning.generator import GenerationRequest, choose_courses
from planning.validator import BoardState, validate_board

MAX_EXTRA_TERMS = 6

Terms = dict[str, list[str]]


@dataclass
class Changes:
    fail: str = ""
    away: str = ""
    max_credits: float | None = None

    def __bool__(self) -> bool:
        return bool(self.fail or self.away or self.max_credits)


def _next(term: str) -> str:
    return str(Term.parse(term).next())


def _ordered(terms: Terms) -> Terms:
    return {t: terms[t] for t in sorted(terms, key=term_sort_key) if terms[t]}


def _finish(terms: Terms, default: str) -> str:
    return max(terms, key=term_sort_key, default=default)


def _arrange(
    engine: RequirementEngine, plan: Terms, done: set[str], start: str, cap: float, min_credits: float, *,
    add: list[str] | None = None, away: str = "", end: str = "",
) -> Terms | None:
    """`plan` plus the courses in `add`, finishing as early as possible (but
    using the terms up to `end` freely) and moving as few of the plan's courses
    as possible. None if it can't fit."""
    codes = [c for term_codes in plan.values() for c in term_codes]
    codes += [c for c in add or [] if c not in codes]
    if not codes:
        return {}
    summers = {t for t in plan if t.startswith("Summer")}
    credits = sum(engine.catalog.credits_of(c) for c in codes)
    end = max(_finish(plan, start), start, end or start, key=term_sort_key)
    for _ in range(MAX_EXTRA_TERMS + 1):
        window = terms_between(start, end, include_summer=bool(summers))
        # only the summers the student already planned to use
        blocked = {t for t in window if t == away or (t.startswith("Summer") and t not in summers)}
        if credits <= cap * (len(window) - len(blocked)):
            result = cpsat.solve(
                engine,
                GenerationRequest(
                    start_term=start,
                    grad_term=end,
                    completed=done,
                    max_credits=cap,
                    min_credits=min(min_credits, cap),
                    include_summer=bool(summers),
                    stay_near={code: term for term, term_codes in plan.items() for code in term_codes},
                    blocked_terms=blocked,
                ),
                codes,
            )
            if result["status"] == "ok" and not result["unplaced"]:
                return _ordered(result["terms"])
        end = _next(end)
    return None


def _regular_terms_between(earlier: str, later: str) -> int:
    """Fall and spring terms after `earlier`, up to `later` (negative if it's sooner)."""
    if term_sort_key(later) < term_sort_key(earlier):
        return -_regular_terms_between(later, earlier)
    return sum(1 for t in terms_between(earlier, later) if t != earlier)


def what_if(user_id: str, changes: Changes) -> dict:
    profile = get_or_create_profile(user_id)
    if not profile.grad_term or not profile.start_term:
        raise MalformedInput("Fill in and save your details first, so there's a plan to work from.")
    req_set, _ = services.requirement_set_for(profile)
    board = services.get_active_plan(user_id)
    engine = engine_for(req_set, plan=board, profile=profile)
    state = services.board_state_for(board, profile)

    # Terms that hold completed courses, or come before the first term to plan, are settled.
    start = max(normalize_term(profile.start_term), current_term(), key=term_sort_key)
    for term in filter(None, state.completed.values()):
        if term_sort_key(term) >= term_sort_key(start):
            start = _next(term)
    settled = dict(state.completed)
    for term, codes in state.planned.items():
        if term_sort_key(term) < term_sort_key(start):
            settled.update(dict.fromkeys(codes, term))
    done = set(settled)

    # The board from here on, plus whatever it still needs.
    on_board = _ordered({t: c for t, c in state.planned.items() if term_sort_key(t) >= term_sort_key(start)})
    max_credits = max([state.max_credits, *(engine.total_taken_credits(c) for c in on_board.values())])
    grad = max(normalize_term(profile.grad_term), start, key=term_sort_key)
    missing, _notes = choose_courses(
        engine,
        GenerationRequest(start_term=start, grad_term=grad, completed=done, locked_placements=on_board),
    )
    base = on_board
    if missing:
        base = _arrange(engine, on_board, done, start, max_credits, state.min_credits, add=missing, end=grad)
        if base is None:
            raise MalformedInput(
                "Your remaining courses don't fit, even with six more terms. Check for a course on your board "
                "that's missing its prerequisite, or raise your credits per term."
            )
    home = {code: term for term, codes in base.items() for code in codes}
    finish = _finish(base, start)

    progress = degree_status(engine.coverage(done | set(home)), 0, 0)
    checked = BoardState(completed=settled, planned=on_board, max_credits=max_credits, min_credits=0)
    problems = []
    if not missing:  # otherwise filling the gaps already put these right
        problems = [
            v.detail
            for v in validate_board(checked, engine, check_requirements=False)
            if v.type in (ops.PREREQ_UNMET, ops.COREQ_UNMET)
        ]

    def card(code: str) -> dict:
        info = engine.catalog.get(code)
        return {"code": code, "title": info.title if info else code, "credits": engine.catalog.credits_of(code)}

    def columns(terms: Terms) -> list[dict]:
        return [
            {"term": t, "credits": engine.total_taken_credits(codes), "courses": [card(c) for c in sorted(codes)]}
            for t, codes in _ordered(terms).items()
        ]

    payload = {
        "baseline": {
            "added": sorted(missing) if on_board else [],
            "generated": not on_board,
            "finish": finish,
            "terms": columns(base),
            "problems": problems + [f"No course found for: {label}" for label in progress["incomplete"]],
        },
        "options": {
            "planned": [{**card(c), "term": t} for t, codes in base.items() for c in sorted(codes)],
            "taken": [
                {**card(c), "term": t}
                for c, t in sorted(settled.items(), key=lambda ct: (ct[1] and term_sort_key(ct[1]) or (0, 0), ct[0]))
                if t and engine.catalog.get(c)
            ],
            "away": [t for t in base if not t.startswith("Summer")],
            "max_credits": max_credits,
        },
        "not_checked": progress["unverified"],
        "scenario": None,
    }
    if changes:
        payload["scenario"] = _scenario(engine, changes, base, home, settled, start, finish, max_credits, state, columns, card)
    return payload


def _scenario(engine: RequirementEngine, changes: Changes, base, home, settled, start, finish, max_credits, state, columns, card) -> dict:
    fail = " ".join(changes.fail.upper().split())
    away = normalize_term(changes.away) if changes.away else ""
    if fail and fail not in home and not (settled.get(fail) and engine.catalog.get(fail)):
        raise MalformedInput(f"{fail} isn't in your plan")
    if away and away not in base:
        raise MalformedInput(f"{away} isn't a term in your plan")
    cap = changes.max_credits or max_credits

    impossible = {"possible": False}
    done = set(settled)
    result: Terms | None = base
    if away or changes.max_credits:
        result = _arrange(engine, base, done, start, cap, state.min_credits, away=away)
        if result is None:
            return impossible

    past: Terms = {}
    failed_in = ""
    if fail:
        # You find out at the end of the term, so that term and the ones before it stand.
        failed_in = next((t for t, codes in result.items() if fail in codes), settled.get(fail, ""))
        if fail in home:
            past = {t: codes for t, codes in result.items() if term_sort_key(t) <= term_sort_key(failed_in)}
            start = max(_next(failed_in), start, key=term_sort_key)
        rest = {t: [c for c in codes if c != fail] for t, codes in result.items() if t not in past}
        passed = (done | {c for codes in past.values() for c in codes}) - {fail}
        rest = _arrange(engine, rest, passed, start, cap, state.min_credits, add=[fail], away=away)
        if rest is None:
            return impossible
        result = {**past, **rest}

    # A failed course sits in two terms: where it was failed and where it's retaken.
    now_at = {code: term for term, codes in _ordered(result).items() for code in codes}
    new_finish = _finish(result, start)
    moved = [{**card(c), "from": home[c], "to": now_at[c]} for c in home if c != fail and now_at[c] != home[c]]
    moved.sort(key=lambda m: (term_sort_key(m["from"]), m["code"]))
    return {
        "possible": True,
        "finish": new_finish,
        "extra_terms": _regular_terms_between(finish, new_finish),
        "terms": columns(result),
        "moved": moved,
        "failed": {
            **card(fail),
            "from": home.get(fail, failed_in),  # another change can move the course before it's failed
            "term": failed_in,
            "retake": now_at[fail],
        } if fail else None,
    }
