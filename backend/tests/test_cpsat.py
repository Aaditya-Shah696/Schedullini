"""CP-SAT placement rules, tested against the solver directly so a silent
fall back to the greedy placer can't make them pass."""

from __future__ import annotations

import pytest

from planning import cpsat
from planning.engine import CatalogIndex, CourseInfo, RequirementEngine
from planning.generator import GenerationRequest, generate_plan


def _info(code, credits=3.0, prereqs=(), coreqs=(), offered=None):
    subject, number = code.split()
    return CourseInfo(
        code=code, subject=subject, number=int(number), title=code, credits=credits,
        prereqs=tuple(tuple(g) for g in prereqs), prereq_text="",
        coreqs=tuple(tuple(g) for g in coreqs), geneds=frozenset(),
        typically_offered=offered or {}, avg_gpa=None,
    )


class _Req:
    key, label, kind, unmodeled, note = "core", "Core", "course_list", "", ""

    def __init__(self, courses):
        self.courses = courses
        self.n_required = len(courses)
        self.min_credits = 0


class _ReqSet:
    """Just enough of a RequirementSet for the engine; no database."""

    def __init__(self, courses, total_credits):
        self.total_credits = total_credits
        self.requirements = self
        self._reqs = [_Req(courses)]

    def all(self):
        return self._reqs


def _engine(infos, entries=None, total_credits=0):
    entries = entries or [{"code": i.code, "alts": []} for i in infos]
    return RequirementEngine(_ReqSet(entries, total_credits), CatalogIndex({i.code: i for i in infos}))


def _request(start="Fall 2026", grad="Spring 2028", **kwargs):
    return GenerationRequest(start_term=start, grad_term=grad, **kwargs)


def _solve(engine, req, codes):
    result = cpsat.solve(engine, req, codes)
    assert result["status"] == "ok", result
    return result


def _term_of(result, code):
    return next(t for t, codes in result["terms"].items() if code in codes)


def _loads(engine, result, terms):
    return [sum(engine.catalog.credits_of(c) for c in result["terms"].get(t, [])) for t in terms]


FOUR_TERMS = ["Fall 2026", "Spring 2027", "Fall 2027", "Spring 2028"]


# --- equivalents --------------------------------------------------------------


@pytest.mark.parametrize("kind", ["prereqs", "coreqs"])
def test_planned_equivalent_satisfies_a_prereq_or_coreq(kind):
    """MATH 257 is planned; CS 450 lists only its equivalent, MATH 415."""
    infos = [_info("MATH 257"), _info("MATH 415"), _info("CS 450", **{kind: [["MATH 415"]]})]
    engine = _engine(infos, [{"code": "MATH 257", "alts": ["MATH 415"]}, {"code": "CS 450", "alts": []}])
    result = _solve(engine, _request(), ["MATH 257", "CS 450"])

    assert result["unplaced"] == []
    order = [FOUR_TERMS.index(_term_of(result, c)) for c in ("MATH 257", "CS 450")]
    assert order[0] < order[1] if kind == "prereqs" else order[0] <= order[1]


def test_unrelated_course_does_not_satisfy_a_prereq():
    infos = [_info("MATH 257"), _info("MATH 415"), _info("CS 450", prereqs=[["MATH 415"]])]
    result = _solve(_engine(infos), _request(), ["MATH 257", "CS 450"])
    assert result["unplaced"] == ["CS 450"]


# --- minimum credits ----------------------------------------------------------


def test_every_term_reaches_the_minimum_when_it_can():
    infos = [_info(f"CS {n}") for n in range(100, 116)]  # 48 credits over four terms
    engine = _engine(infos)
    result = _solve(engine, _request(min_credits=12), list(engine.catalog.courses))
    assert _loads(engine, result, FOUR_TERMS) == [12, 12, 12, 12]


def test_too_few_credits_leaves_one_light_term_at_the_end():
    infos = [_info(f"CS {n}") for n in range(100, 107)]  # 21 credits, enough for one full term
    engine = _engine(infos)
    result = _solve(engine, _request(min_credits=12), list(engine.catalog.courses))
    loads = _loads(engine, result, FOUR_TERMS)

    assert result["unplaced"] == []
    assert loads[2:] == [0, 0]  # finishes early instead of spreading thin
    assert sorted(loads[:2]) == [9, 12]


def test_no_empty_term_before_the_last_course():
    """CS 200 only runs in spring, so the fall before it must not sit empty."""
    infos = [_info(f"CS {n}") for n in range(100, 108)]
    infos.append(_info("CS 200", prereqs=[["CS 100"]], offered={"fall": False, "spring": True}))
    engine = _engine(infos)
    result = _solve(engine, _request(min_credits=12), list(engine.catalog.courses))
    loads = _loads(engine, result, FOUR_TERMS)
    last = max(i for i, load in enumerate(loads) if load)
    assert all(loads[: last + 1]), loads


def test_minimum_never_costs_a_course():
    """A long prerequisite chain cannot be full time; every course still lands."""
    infos = [_info("CS 100", 1)] + [_info(f"CS {n}", 1, prereqs=[[f"CS {n - 1}"]]) for n in range(101, 104)]
    engine = _engine(infos)
    result = _solve(engine, _request(min_credits=18), list(engine.catalog.courses))
    assert result["unplaced"] == []
    assert _loads(engine, result, FOUR_TERMS) == [1, 1, 1, 1]


def test_summer_has_no_minimum():
    infos = [_info(f"CS {n}") for n in range(100, 108)]
    engine = _engine(infos)
    req = _request("Spring 2027", "Fall 2027", include_summer=True, min_credits=12)
    result = _solve(engine, req, list(engine.catalog.courses))
    loads = _loads(engine, result, ["Spring 2027", "Fall 2027"])
    assert all(load == 0 or load >= 12 for load in loads), result["terms"]


def test_locked_courses_count_toward_the_minimum():
    infos = [_info(f"CS {n}") for n in range(100, 108)]
    engine = _engine(infos)
    locked = {"Fall 2026": ["CS 100", "CS 101", "CS 102"]}
    rest = [c for c in engine.catalog.courses if c not in locked["Fall 2026"]]
    result = _solve(engine, _request(grad="Spring 2027", min_credits=12, locked_placements=locked), rest)
    assert _loads(engine, result, ["Fall 2026", "Spring 2027"]) == [12, 12]


def test_unavoidable_light_term_is_explained():
    engine = _engine([_info("CS 100")])
    result = generate_plan(engine, _request(min_credits=12))
    assert result["engine"] == "cpsat"
    assert any("below the 12-credit minimum" in s for s in result["suggestions"]), result["suggestions"]


# --- prerequisites no requirement lists ---------------------------------------


def _plan(infos, required, **kwargs):
    engine = _engine(infos, [{"code": c, "alts": []} for c in required])
    result = generate_plan(engine, _request(min_credits=0, **kwargs))
    return result, {c for codes in result["terms"].values() for c in codes}


def test_unlisted_prereq_chain_is_added_and_explained():
    infos = [_info("MATH 241"), _info("MATH 285", prereqs=[["MATH 241"]]), _info("CS 450", prereqs=[["MATH 285"]])]
    result, placed = _plan(infos, ["CS 450"])
    assert placed == {"CS 450", "MATH 285", "MATH 241"}
    assert result["unplaced"] == []
    assert "Added MATH 241, MATH 285: needed before or alongside CS 450." in result["suggestions"]


def test_added_prereq_is_the_cheapest_reachable_option():
    infos = [
        _info("CS 100", prereqs=[["CS 101", "CS 102", "CS 103", "CS 999"]]),
        _info("CS 101", 3, prereqs=[["CS 104"]]),  # 6 credits with its own prereq
        _info("CS 102", 4),
        _info("CS 103", 1, prereqs=[["CS 999"]]),  # not reachable
        _info("CS 104", 3),
    ]
    _, placed = _plan(infos, ["CS 100"])
    assert placed == {"CS 100", "CS 102"}


def test_nothing_is_added_when_a_completed_or_planned_course_already_fits():
    infos = [_info("CS 100"), _info("CS 101"), _info("CS 200", prereqs=[["CS 100", "CS 101"]])]
    assert _plan(infos, ["CS 200"], completed={"CS 101"})[1] == {"CS 200"}
    assert _plan(infos, ["CS 101", "CS 200"])[1] == {"CS 101", "CS 200"}


def test_unreachable_or_circular_prereqs_leave_the_course_unplaced():
    infos = [
        _info("CS 100", prereqs=[["CS 999"]]),
        _info("CS 200", prereqs=[["CS 201"]]),
        _info("CS 201", prereqs=[["CS 200"]]),
    ]
    result, placed = _plan(infos, ["CS 100", "CS 200"])
    assert placed == set()
    assert set(result["unplaced"]) == {"CS 100", "CS 200"}


def test_added_courses_may_be_each_others_corequisites():
    infos = [
        _info("CS 100", prereqs=[["CS 101"]]),
        _info("CS 101", coreqs=[["CS 102"]]),
        _info("CS 102", coreqs=[["CS 101"]]),
    ]
    result, placed = _plan(infos, ["CS 100"])
    assert placed == {"CS 100", "CS 101", "CS 102"}
    assert result["unplaced"] == []
