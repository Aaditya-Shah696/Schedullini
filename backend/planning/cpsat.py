"""CP-SAT placement.

Booleans x[course, term]. Hard constraints, each registered under an
assumption literal so an UNSAT verdict yields a readable unsat core:

- each selected course placed exactly once (drop-allowed relaxed to <= 1)
- prereq precedence (every enforceable OR-group satisfied strictly earlier)
- coreq same-or-earlier
- per-term credit band
- offering patterns (only where typically offered, when known)

Objective: maximize placements, prefer higher-GPA geneds, smooth loads.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from core.terms import Term, terms_between

if TYPE_CHECKING:  # pragma: no cover
    from planning.engine import RequirementEngine
    from planning.generator import GenerationRequest

from ortools.sat.python import cp_model  # ImportError caught by caller

SOLVE_TIMEOUT_SECONDS = 20.0


def solve(engine: "RequirementEngine", req: "GenerationRequest", selected: list[str]) -> dict:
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
            if not allowed:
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
    for c in courses:
        info = catalog.get(c)
        for group in info.prereqs:
            members = [m for m in group if catalog.get(m)]
            satisfied_by_completed = any(m in completed_expanded for m in group)
            if satisfied_by_completed:
                continue
            in_plan_members = [m for m in members if m in placed]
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
            coreq_members = [m for m in group if m in placed]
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

    # Per-term credit band (x10 scale for half-credit precision).
    max_c = int(req.max_credits * 10)
    lit_band = assume(f"per-term credit cap of {req.max_credits:g}")
    for t in terms:
        load = sum(int(catalog.credits_of(c) * 10) * x[(c, t)] for c in courses)
        locked_load = int(sum(catalog.credits_of(c) for c in req.locked_placements.get(t, [])) * 10)
        model.Add(load + locked_load <= max_c).OnlyEnforceIf(lit_band)

    # Objective: place everything (heavily weighted), prefer easy geneds, smooth loads.
    place_reward = []
    for c in courses:
        info = catalog.get(c)
        weight = 1000
        if info.geneds and info.avg_gpa:
            weight += int(info.avg_gpa * 10)
        place_reward.append(weight * placed[c])
    # Smoothness: penalize deviation above a soft target load.
    soft_target = int(min(req.max_credits, 16) * 10)
    overloads = []
    for t in terms:
        load = sum(int(catalog.credits_of(c) * 10) * x[(c, t)] for c in courses)
        over = model.NewIntVar(0, 10000, f"over_{t}")
        model.Add(over >= load - soft_target)
        overloads.append(over)
    model.Maximize(sum(place_reward) - sum(overloads))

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
