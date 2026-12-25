"""CP-SAT placement.

Booleans x[course, term]. Hard constraints, each registered under an
assumption literal so an UNSAT verdict yields a readable unsat core:

- each selected course placed at most once
- prereq precedence (every enforceable OR-group satisfied strictly earlier,
  by a listed course or a declared equivalent)
- coreq same-or-earlier (likewise)
- per-term credit cap
- offering patterns (only where typically offered, when known)

Objective, in order: place every course, then keep each fall/spring term at
or above the credit minimum until the last course is placed, then smooth
loads. The minimum is soft, as in the validator: the credits left may simply
not fill every term. With `stay_near`, moving as few courses as possible comes
before both credit goals.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from core.terms import Term, terms_between

if TYPE_CHECKING:  # pragma: no cover
    from planning.engine import RequirementEngine
    from planning.generator import GenerationRequest

from ortools.sat.python import cp_model  # ImportError caught by caller

SOLVE_TIMEOUT_SECONDS = 20.0

# Penalties. Credits are in tenths, so a missing credit costs 30 and an
# overload credit 10.
SHORTFALL_WEIGHT = 3
LIGHT_TERM_WEIGHT = 20  # one light term beats several slightly light ones


def solve(engine: RequirementEngine, req: GenerationRequest, selected: list[str]) -> dict:
    catalog = engine.catalog
    terms = terms_between(req.start_term, req.grad_term, include_summer=req.include_summer)
    if not terms or not selected:
        return {"status": "infeasible", "infeasible": ["no open terms between the start and graduation terms"], "terms": {}}

    courses = [c for c in selected if catalog.get(c)]
    model = cp_model.CpModel()
    term_index = {t: i for i, t in enumerate(terms)}
    seasons = {t: Term.parse(t).season.lower() for t in terms}

    x: dict[tuple[str, str], cp_model.IntVar] = {}
    placed: dict[str, cp_model.IntVar] = {}
    for c in courses:
        info = catalog.get(c)
        for t in terms:
            allowed = True
            if info.typically_offered:
                allowed = info.typically_offered.get(seasons[t], True) is not False
            var = model.NewBoolVar(f"x_{c}_{t}")
            if not allowed or t in req.blocked_terms:
                model.Add(var == 0)
            x[(c, t)] = var
        placed[c] = model.NewBoolVar(f"placed_{c}")
        model.Add(sum(x[(c, t)] for t in terms) == placed[c])

    assumptions: dict[int, str] = {}

    def assume(name: str) -> cp_model.IntVar:
        lit = model.NewBoolVar(f"a_{len(assumptions)}")
        assumptions[lit.Index()] = name
        return lit

    # Prereq/coreq precedence, literal-guarded for the unsat core.
    # Locked placements before this window count as satisfied too (mirrors
    # place_greedy's taken_before seeding).
    locked_codes = {c for codes in req.locked_placements.values() for c in codes}
    completed_expanded = engine.expand_taken(set(req.completed) | locked_codes)

    def planned_members(group: tuple[str, ...]) -> list[str]:
        """Courses being placed that satisfy `group`, directly or as a
        declared equivalent (same rule as engine.prereqs_met)."""
        return [m for m in courses if not engine.equivalents(m).isdisjoint(group)]

    for c in courses:
        info = catalog.get(c)
        for group in info.prereqs:
            satisfied_by_completed = any(m in completed_expanded for m in group)
            if satisfied_by_completed:
                continue
            in_plan_members = planned_members(group)
            lit = assume(f"prerequisite of {c}: needs one of {' / '.join(group)}")
            if not in_plan_members:
                # Unsatisfiable unless the course is simply not placed.
                model.Add(placed[c] == 0).OnlyEnforceIf(lit)
                continue
            for t in terms:
                earlier_sum = sum(
                    x[(m, t2)] for m in in_plan_members for t2 in terms if term_index[t2] < term_index[t]
                )
                model.Add(earlier_sum >= x[(c, t)]).OnlyEnforceIf(lit)
        for group in info.coreqs:
            if any(m in completed_expanded for m in group):
                continue
            coreq_members = planned_members(group)
            lit = assume(f"corequisite of {c}: needs one of {' / '.join(group)}")
            if not coreq_members:
                model.Add(placed[c] == 0).OnlyEnforceIf(lit)
                continue
            for t in terms:
                same_or_earlier = sum(
                    x[(m, t2)]
                    for m in coreq_members
                    for t2 in terms
                    if term_index[t2] <= term_index[t]
                )
                model.Add(same_or_earlier >= x[(c, t)]).OnlyEnforceIf(lit)

    # Per-term load, including locked courses (x10 scale for half-credit precision).
    def tenths(credits: float) -> int:
        return round(credits * 10)

    max_c = tenths(req.max_credits)
    load = {
        t: sum(tenths(catalog.credits_of(c)) * x[(c, t)] for c in courses)
        + tenths(sum(catalog.credits_of(c) for c in req.locked_placements.get(t, [])))
        for t in terms
    }
    lit_cap = assume(f"per-term credit cap of {req.max_credits:g}")
    for t in terms:
        model.Add(load[t] <= max_c).OnlyEnforceIf(lit_cap)

    # Smoothness: penalize load above a soft target.
    soft_target = min(max_c, 160)
    penalties = []
    worst_penalty = 0
    for t in terms:
        over = model.NewIntVar(0, 10000, f"over_{t}")
        model.Add(over >= load[t] - soft_target)
        penalties.append(over)
        worst_penalty += max_c - soft_target

    # Minimum credits: applies to every fall/spring term up to the last one
    # used, so a student can finish early but not sit out a term midway.
    min_c = min(tenths(req.min_credits), max_c)
    for i, t in enumerate(terms):
        if min_c <= 0 or seasons[t] == "summer" or t in req.blocked_terms:
            continue
        needed = model.NewBoolVar(f"needed_{t}")
        if any(req.locked_placements.get(t2) for t2 in terms[i:]):
            model.Add(needed == 1)
        for c in courses:
            model.Add(sum(x[(c, t2)] for t2 in terms[i:]) <= needed)
        light = model.NewBoolVar(f"light_{t}")
        short = model.NewIntVar(0, min_c, f"short_{t}")
        model.Add(short >= min_c * needed - load[t])
        model.Add(short <= min_c * light)
        penalties += [SHORTFALL_WEIGHT * short, LIGHT_TERM_WEIGHT * light]
        worst_penalty += SHORTFALL_WEIGHT * min_c + LIGHT_TERM_WEIGHT

    # One moved course outweighs every credit penalty combined.
    move_weight = worst_penalty + 1
    for c in courses:
        if c in req.stay_near:
            penalties.append(move_weight * (placed[c] - x.get((c, req.stay_near[c]), 0)))
            worst_penalty += move_weight

    # Placing a course outweighs every penalty combined; among courses that
    # compete for the last seat, prefer easier geneds.
    easy_bonus = {
        c: int(info.avg_gpa * 10) if (info := catalog.get(c)).geneds and info.avg_gpa else 0 for c in courses
    }
    place_weight = worst_penalty + sum(easy_bonus.values()) + 1
    model.Maximize(sum((place_weight + easy_bonus[c]) * placed[c] for c in courses) - sum(penalties))

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = SOLVE_TIMEOUT_SECONDS
    solver.parameters.num_search_workers = 4
    model.AddAssumptions(list_of_literals(model, assumptions))

    status = solver.Solve(model)
    if status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        terms_out: dict[str, list[str]] = {t: list(req.locked_placements.get(t, [])) for t in terms}
        unplaced = []
        for c in courses:
            spot = next((t for t in terms if solver.Value(x[(c, t)]) == 1), None)
            if spot is None:
                unplaced.append(c)
            else:
                terms_out[spot].append(c)
        return {
            "status": "ok",
            "engine": "cpsat",
            "terms": {t: codes for t, codes in terms_out.items() if codes},
            "unplaced": unplaced,
            "infeasible": [],
        }
    if status == cp_model.INFEASIBLE:
        core = solver.SufficientAssumptionsForInfeasibility()
        reasons = sorted({assumptions[i] for i in core if i in assumptions}) or [
            "the requirement set cannot fit in the remaining terms"
        ]
        return {"status": "infeasible", "engine": "cpsat", "terms": {}, "unplaced": [], "infeasible": reasons}
    return {"status": "timeout", "engine": "cpsat", "terms": {}, "unplaced": [], "infeasible": []}


def list_of_literals(model: cp_model.CpModel, assumptions: dict[int, str]):
    return [model.GetBoolVarFromProtoIndex(i) for i in assumptions]
