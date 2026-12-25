"""What-if replanning: one setback at a time, checked against the rules."""

import uuid

import pytest

from accounts.models import CompletedCourse, Profile
from catalog.models import Major
from core.exceptions import MalformedInput
from core.terms import term_sort_key
from planning import services
from planning.engine import engine_for
from planning.models import Plan, PlanCourse, PlanEvent
from planning.validator import BoardState, validate_board
from planning.what_if import Changes, what_if

pytestmark = pytest.mark.django_db

DONE = {
    "CS 124": "Fall 2025", "MATH 221": "Fall 2025", "RHET 105": "Fall 2025",
    "CS 128": "Spring 2026", "CS 173": "Spring 2026", "MATH 231": "Spring 2026",
}


@pytest.fixture
def cs_student(real_catalog):
    """A real Computer Science student with a generated board."""
    profile = Profile.objects.create(
        user_id=uuid.uuid4(), email="whatif@test.edu", major=Major.objects.get(name="Computer Science"),
        catalog_year="2024", start_term="Fall 2027", grad_term="Fall 2030", max_credits=18,
    )
    for code, term in DONE.items():
        CompletedCourse.objects.create(profile=profile, code=code, term=term, source="manual")
    services.generate_into_plan(str(profile.user_id))
    return profile


def ask(profile, **changes):
    return what_if(str(profile.user_id), Changes(**changes))


def placements(terms):
    return {(t["term"], c["code"]) for t in terms for c in t["courses"]}


def assert_valid(profile, terms, max_credits, failed=None):
    """The replanned terms break no rule. A failed attempt counts for nothing."""
    engine = engine_for(services.requirement_set_for(profile)[0], profile=profile)
    planned = {}
    for t in terms:
        codes = [c["code"] for c in t["courses"]]
        if failed and t["term"] == failed["term"]:
            codes.remove(failed["code"])
        planned[t["term"]] = codes
    completed = {c: t for c, t in DONE.items() if not failed or c != failed["code"]}
    state = BoardState(completed=completed, planned=planned, max_credits=max_credits, min_credits=0)
    problems = [
        v.detail
        for v in validate_board(state, engine, check_requirements=True)
        # A course taken alongside the failed one still had it alongside.
        if not (failed and v.type == "coreq_unmet" and f"in {failed['term']} needs" in v.detail and failed["code"] in v.detail)
    ]
    assert problems == []


def test_with_no_change_it_returns_the_board_and_saves_nothing(cs_student):
    before = (Plan.objects.values_list("version").get(), PlanCourse.objects.count(), PlanEvent.objects.count())
    result = ask(cs_student)
    ask(cs_student, fail="CS 225", away="Spring 2028", max_credits=15)
    assert before == (Plan.objects.values_list("version").get(), PlanCourse.objects.count(), PlanEvent.objects.count())

    assert result["scenario"] is None
    assert placements(result["baseline"]["terms"]) == set(PlanCourse.objects.values_list("term", "code"))
    assert (result["baseline"]["added"], result["baseline"]["generated"], result["baseline"]["problems"]) == ([], False, [])
    assert "Language Requirement" in result["not_checked"]


def test_every_failed_course_gets_a_valid_plan_close_to_the_old_one(cs_student):
    base = ask(cs_student)
    for course in [*base["options"]["planned"], *base["options"]["taken"]]:
        s = ask(cs_student, fail=course["code"].lower())["scenario"]
        assert s["possible"], course
        assert s["failed"]["term"] == course["term"]
        assert term_sort_key(s["failed"]["retake"]) > term_sort_key(course["term"])
        assert 0 <= s["extra_terms"] <= 2
        assert len(s["moved"]) <= 8, (course, s["moved"])
        # Nothing up to the end of the failed term changes.
        assert all(term_sort_key(m["from"]) > term_sort_key(course["term"]) for m in s["moved"])
        assert_valid(cs_student, s["terms"], 18, s["failed"])


def test_time_away_empties_that_term(cs_student):
    for away in ask(cs_student)["options"]["away"]:
        s = ask(cs_student, away=away)["scenario"]
        assert s["possible"]
        assert away not in [t["term"] for t in s["terms"]]
        assert s["extra_terms"] >= 1
        assert_valid(cs_student, s["terms"], 18)


def test_a_lighter_load_is_never_exceeded_and_changes_can_be_combined(cs_student):
    lighter = ask(cs_student, max_credits=13)["scenario"]
    assert max(t["credits"] for t in lighter["terms"]) <= 13
    assert lighter["extra_terms"] >= 1
    assert_valid(cs_student, lighter["terms"], 13)

    both = ask(cs_student, max_credits=15, away="Spring 2028", fail="CS 225")["scenario"]
    assert "Spring 2028" not in [t["term"] for t in both["terms"]]
    assert_valid(cs_student, both["terms"], 15, both["failed"])
    planned = {c["code"]: c["term"] for c in ask(cs_student)["options"]["planned"]}
    assert both["failed"]["from"] == planned["CS 225"]


def test_an_impossible_load_says_so(cs_student):
    assert ask(cs_student, max_credits=6)["scenario"] == {"possible": False}


def test_an_unfinished_board_is_completed_around_the_students_own_choices(cs_student):
    PlanCourse.objects.exclude(code="CS 225").delete()
    [term] = PlanCourse.objects.values_list("term", flat=True)
    base = ask(cs_student)["baseline"]
    assert (term, "CS 225") in placements(base["terms"])
    assert len(base["added"]) > 20
    assert_valid(cs_student, base["terms"], 18)

    PlanCourse.objects.all().delete()
    base = ask(cs_student)["baseline"]
    assert base["generated"]
    assert base["added"] == []


def test_a_course_planned_before_the_first_term_counts_as_taken(cs_student):
    plan = services.get_active_plan(str(cs_student.user_id))
    PlanCourse.objects.create(plan=plan, code="CS 105", term="Spring 2027", position=0)
    options = ask(cs_student)["options"]
    assert "CS 105" in [c["code"] for c in options["taken"]]
    assert "Spring 2027" not in options["away"]


def test_a_board_that_breaks_a_prerequisite_is_reported(cs_student):
    PlanCourse.objects.filter(code="CS 225").update(term="Spring 2030")
    problems = ask(cs_student)["baseline"]["problems"]
    assert any("CS 225" in p for p in problems)


@pytest.mark.parametrize("changes", [{"fail": "CS 999"}, {"away": "Spring 2040"}, {"away": "someday"}])
def test_unknown_choices_are_refused(cs_student, changes):
    with pytest.raises(MalformedInput):
        ask(cs_student, **changes)
