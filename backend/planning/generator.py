"""Schedule generator.

`generate_plan` selects courses to cover every computable requirement via
RequirementEngine, then places them. Placement strategy:

- CP-SAT (planning/cpsat.py) when OR-Tools is available — prereq precedence,
  coreq same-or-earlier, credit cap and minimum, offering patterns, soft objectives, and
  unsat-core infeasibility explanations.
- Greedy fallback otherwise (or when the solver times out): topological-ish
  placement honoring prereqs and credit caps, alternating major/gened.

Both paths return the same shape:
    {"terms": {term: [codes]}, "suggestions": [...], "unplaced": [...],
     "engine": "cpsat"|"greedy", "infeasible": [...]}
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from core.terms import term_sort_key, terms_between
from planning.engine import RequirementEngine

log = logging.getLogger(__name__)


@dataclass
class GenerationRequest:
    start_term: str
    grad_term: str
    completed: set[str] = field(default_factory=set)
    max_credits: float = 18.0
    min_credits: float = 12.0
    include_summer: bool = False
    total_credits: float | None = None  # default: requirement set's total
    prefer_easier_geneds: bool = True
    locked_placements: dict[str, list[str]] = field(default_factory=dict)  # keep these where they are
    # Used by planning/what_if.py; the greedy fallback ignores both.
    stay_near: dict[str, str] = field(default_factory=dict)  # code -> term it should stay in if it can
    blocked_terms: set[str] = field(default_factory=set)  # place nothing here


def select_courses(engine: RequirementEngine, req: GenerationRequest) -> tuple[list[str], list[str]]:
    """Choose the set of codes that covers every computable requirement.

    Returns (selected_codes, suggestions). Coverage is recomputed fresh before
    each requirement (gened categories multi-count, so an earlier selection
    can already satisfy a later overlapping requirement).
    """
    taken = set(req.completed)
    for codes in req.locked_placements.values():
        taken |= set(codes)
    selected: list[str] = []
    suggestions: list[str] = []
    claimed: set[str] = set(taken)

    for requirement in engine.requirements:
        if requirement.unmodeled:
            suggestions.append(f"Not checked: {requirement.label}: {requirement.unmodeled}")
        if requirement.kind == "unmodeled":
            continue

        progress = next(p for p in engine.coverage(taken | set(selected)) if p.key == requirement.key)
        if progress.complete:
            continue

        if requirement.kind == "course_list":
            # "All of" lists need every remaining entry; "choose n" lists stop early.
            need_n, need_credits = progress.remaining_n, progress.remaining_credits
            for entry in progress.remaining_courses:
                if need_n <= 0 and need_credits <= 0:
                    break
                candidates = [entry["code"], *entry.get("alts", [])]
                choice = next((c for c in candidates if engine.catalog.get(c)), None)
                if choice is None:
                    suggestions.append(f"{progress.label}: {entry['code']} is missing from the catalog")
                    continue
                if choice not in claimed:
                    selected.append(choice)
                    claimed.add(choice)
                need_n -= 1
                need_credits -= engine.catalog.credits_of(choice)
        else:
            pool = [
                c
                for c in engine.candidates_for(progress.key, taken | set(selected))
                if c not in claimed and engine.catalog.get(c)
            ]
            if requirement.kind == "gened_category" and req.prefer_easier_geneds:
                pool.sort(key=lambda c: (-(engine.catalog.get(c).avg_gpa or 0.0), c))
            else:  # curated picks first, then lower-numbered courses with fewer prereqs
                prefer = (requirement.course_filter or {}).get("prefer") or []
                pool.sort(
                    key=lambda c: (
                        prefer.index(c) if c in prefer else len(prefer),
                        len(engine.catalog.get(c).prereqs),
                        engine.catalog.get(c).number,
                        c,
                    )
                )
            need_n = progress.remaining_n
            need_credits = progress.remaining_credits
            for code in pool:
                if need_n <= 0 and need_credits <= 0:
                    break
                selected.append(code)
                claimed.add(code)
                need_n -= 1
                need_credits -= engine.catalog.credits_of(code)
            if need_n > 0 or need_credits > 0:
                suggestions.append(
                    f"{progress.label}: not enough catalog candidates to fully cover this requirement"
                )

    return selected, suggestions


def add_missing_prereqs(
    engine: RequirementEngine, taken: set[str], selected: list[str]
) -> tuple[list[str], list[str]]:
    """Prerequisites and corequisites that `selected` needs but no requirement
    lists (e.g. MATH 285 for CS 450). Without them the course can't be placed.

    Returns (extra_codes, suggestions). Each unmet OR-group is filled by the
    member that adds the fewest credits, counting its own prerequisites. A
    group nothing in the catalog can fill is left alone, and the course then
    shows up as unplaced.
    """
    catalog = engine.catalog

    def unmet(code: str, have: set[str], visiting: frozenset[str] = frozenset()) -> list[list[str]]:
        # A course can sit beside its corequisite, so `code` and the courses
        # that led here count for those. They can't also come before it.
        return engine.unmet_prereq_groups(code, have - visiting - {code}) + engine.unmet_coreq_groups(
            code, have | visiting | {code}
        )

    def chain(code: str, have: set[str], visiting: frozenset[str]) -> list[str] | None:
        """`code` plus everything it still needs, or None if unreachable."""
        if catalog.get(code) is None or code in visiting:
            return None
        added = [code]
        for group in unmet(code, have, visiting):
            if engine.expand_taken(added[1:]) & set(group):
                continue  # filled by an earlier group's chain
            best = cheapest(group, have | set(added), visiting | {code})
            if best is None:
                return None
            added += best
        return added

    def cheapest(group: list[str], have: set[str], visiting: frozenset[str]) -> list[str] | None:
        chains = [c for m in sorted(group) if (c := chain(m, have, visiting)) is not None]
        return min(chains, key=lambda c: (sum(catalog.credits_of(x) for x in c), c), default=None)

    have = taken | set(selected)
    extra: list[str] = []
    suggestions: list[str] = []
    for code in selected:
        added_here: list[str] = []
        for group in unmet(code, have):
            if engine.expand_taken(added_here) & set(group):
                continue
            added = cheapest(group, have, frozenset({code}))
            if added is None:
                continue
            extra += added
            added_here += added
            have |= set(added)
            suggestions.append(f"Added {', '.join(sorted(added))}: needed before or alongside {code}.")
    return extra, suggestions


def place_greedy(
    engine: RequirementEngine, req: GenerationRequest, selected: list[str]
) -> tuple[dict[str, list[str]], list[str]]:
    """Greedy placement honoring prereqs, credit caps, and offering patterns."""
    terms = terms_between(req.start_term, req.grad_term, include_summer=req.include_summer)
    if not terms:
        return {}, list(selected)

    catalog = engine.catalog
    remaining = [c for c in selected if catalog.get(c)]
    placed: dict[str, list[str]] = {t: list(req.locked_placements.get(t, [])) for t in terms}
    # Locked placements before this window must be seeded here too (never
    # reached via the end-of-term union below).
    locked_codes = {c for codes in req.locked_placements.values() for c in codes}
    taken_before = set(req.completed) | locked_codes

    # Longest-prereq-chain-first priority so gating courses land early.
    depth_cache: dict[str, int] = {}

    def chain_depth(code: str, seen: frozenset[str] = frozenset()) -> int:
        if code in depth_cache:
            return depth_cache[code]
        info = catalog.get(code)
        if info is None or code in seen:
            return 0
        best = 0
        for group in info.prereqs:
            group_best = min((chain_depth(m, seen | {code}) for m in group if catalog.get(m)), default=0)
            best = max(best, 1 + group_best)
        depth_cache[code] = best
        return best

    dependents: dict[str, int] = {c: 0 for c in remaining}
    for c in remaining:
        info = catalog.get(c)
        for group in info.prereqs:
            for member in group:
                if member in dependents:
                    dependents[member] += 1

    for term in terms:
        season = term.split()[0].lower()
        term_codes = placed[term]
        credits = sum(catalog.credits_of(c) for c in term_codes)
        while remaining and credits < req.max_credits:
            eligible = [
                c
                for c in remaining
                if engine.prereqs_met(c, taken_before)
                and credits + catalog.credits_of(c) <= req.max_credits
                and _offered(catalog.get(c), season)
            ]
            if not eligible:
                break
            majors_in_term = sum(1 for c in term_codes if not catalog.get(c).geneds)
            geneds_in_term = len(term_codes) - majors_in_term
            eligible.sort(
                key=lambda c: (
                    -dependents.get(c, 0),
                    -chain_depth(c),
                    catalog.get(c).number,
                    c,
                )
            )
            if majors_in_term > geneds_in_term:  # alternate major/gened placement
                balanced = [c for c in eligible if catalog.get(c).geneds]
                eligible = balanced or eligible
            choice = eligible[0]
            term_codes.append(choice)
            remaining.remove(choice)
            credits += catalog.credits_of(choice)
        taken_before |= set(term_codes)

    return {t: codes for t, codes in placed.items() if codes}, remaining


def select_filler(engine: RequirementEngine, claimed: set[str], credits_needed: float) -> list[str]:
    """Free-elective filler: once every requirement is covered, pick
    higher-GPA courses with prereqs already satisfiable to close a credit
    gap; placement still enforces real precedence once these join `selected`.
    """
    if credits_needed <= 0:
        return []
    candidates = [c for c in engine.catalog.courses if c not in claimed and engine.prereqs_met(c, claimed)]
    candidates.sort(key=lambda c: (-(engine.catalog.get(c).avg_gpa or 0.0), engine.catalog.get(c).number, c))
    picked: list[str] = []
    remaining = credits_needed
    for c in candidates:
        if remaining <= 0:
            break
        picked.append(c)
        remaining -= engine.catalog.credits_of(c)
    return picked


def choose_courses(engine: RequirementEngine, req: GenerationRequest) -> tuple[list[str], list[str]]:
    """Everything still to be placed: requirements, the prerequisites they
    need, and free electives up to the credit total. Returns (codes, suggestions)."""
    selected, suggestions = select_courses(engine, req)

    # Fill credit gap before placement so filler gets the same
    # precedence-aware placement as everything else.
    taken = set(req.completed)
    for codes in req.locked_placements.values():
        taken |= set(codes)
    prereqs, prereq_notes = add_missing_prereqs(engine, taken, selected)
    selected = selected + prereqs
    suggestions += prereq_notes
    total_target = req.total_credits or engine.req_set.total_credits
    claimed = taken | set(selected)
    credits_short = round(max(0.0, total_target - engine.total_taken_credits(claimed)), 2)
    if credits_short > 0:
        selected = selected + select_filler(engine, claimed, credits_short)
    return selected, suggestions


def generate_plan(engine: RequirementEngine, req: GenerationRequest) -> dict:
    selected, suggestions = choose_courses(engine, req)
    taken = set(req.completed)
    for codes in req.locked_placements.values():
        taken |= set(codes)
    total_target = req.total_credits or engine.req_set.total_credits

    result: dict | None = None
    try:
        from planning import cpsat

        result = cpsat.solve(engine, req, selected)
    except ImportError:
        log.info("OR-Tools unavailable; using greedy placement")
    except Exception:
        log.exception("CP-SAT solve failed; falling back to greedy")

    if result is None or result.get("status") in ("error", "timeout"):
        terms, unplaced = place_greedy(engine, req, selected)
        result = {"terms": terms, "unplaced": unplaced, "engine": "greedy", "infeasible": []}
    elif result.get("status") == "infeasible":
        terms, unplaced = place_greedy(engine, req, selected)
        result = {
            "terms": terms,
            "unplaced": unplaced,
            "engine": "greedy",
            "infeasible": result.get("infeasible", []),
        }

    # Re-derive credits_short from what actually got placed (unplaced
    # filler/electives don't count).
    planned_codes = {c for codes in result["terms"].values() for c in codes}
    total_placed = engine.total_taken_credits(taken | planned_codes)
    credits_short = round(max(0.0, total_target - total_placed), 2)
    if credits_short > 0:
        suggestions.append(
            f"Plan reaches {total_placed:g} of {total_target:g} required credits "
            f"({credits_short:g} short); add free electives to close the gap."
        )
    for term, codes in result["terms"].items():
        load = engine.total_taken_credits(codes)
        if load < req.min_credits and not term.startswith("Summer"):
            suggestions.append(f"{term} has {load:g} credits, below the {req.min_credits:g}-credit minimum.")
    for code in result.get("unplaced", []):
        suggestions.append(f"Could not place {code} before graduation; consider extending or overloading.")
    for reason in result.get("infeasible", []):
        suggestions.append(f"Constraint conflict: {reason}")

    ordered = dict(sorted(result["terms"].items(), key=lambda kv: term_sort_key(kv[0])))
    return {
        "terms": ordered,
        "suggestions": suggestions,
        "unplaced": result.get("unplaced", []),
        "engine": result.get("engine", "greedy"),
        "infeasible": result.get("infeasible", []),
        "credits_short": credits_short,
    }


def _offered(info, season: str) -> bool:
    if info is None or not info.typically_offered:
        return True  # unknown pattern -> allow
    return info.typically_offered.get(season, True) is not False
