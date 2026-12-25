import pytest

pytestmark = pytest.mark.django_db


def _by_key(coverage):
    return {p.key: p for p in coverage}


def test_course_list_counts_alts_once(engine):
    cov = _by_key(engine.coverage({"CS 124", "MATH 213"}))  # MATH 213 is CS 173's alt
    core = cov["core"]
    assert "CS 124" in core.satisfied_by
    assert "MATH 213" in core.satisfied_by
    assert core.remaining_n == 4
    remaining_codes = {e["code"] for e in core.remaining_courses}
    assert "CS 173" not in remaining_codes


def test_credits_filter_single_count_against_major(engine):
    # CS 407/440 are 400-level CS: they fill tech_electives.
    cov = _by_key(engine.coverage({"CS 407", "CS 440"}))
    te = cov["tech_electives"]
    assert te.complete
    assert te.satisfied_by == ["CS 407", "CS 440"]


def test_gened_multi_count_and_credit_math(engine):
    cov = _by_key(engine.coverage({"PHIL 101", "MUS 130", "RHET 105"}))
    hum = cov["humanities"]
    assert hum.complete
    comp = cov["comp_1"]
    assert comp.complete
    assert comp.satisfied_by == ["RHET 105"]


def test_unmodeled_excluded_from_math(engine):
    cov = _by_key(engine.coverage(set()))
    lang = cov["language"]
    assert lang.computed is False
    assert "high school" in lang.unmodeled
    assert lang.complete is False  # never claims completion


def test_prereqs_met_with_equivalents(engine):
    # CS 225 needs CS 128 AND (CS 173 or MATH 213)
    assert engine.prereqs_met("CS 225", {"CS 128", "MATH 213"})
    assert not engine.prereqs_met("CS 225", {"CS 128"})
    groups = engine.unmet_prereq_groups("CS 225", {"CS 128"})
    assert groups == [["CS 173", "MATH 213"]]


def test_candidates_for(engine):
    candidates = engine.candidates_for("humanities", {"PHIL 101"})
    assert candidates == ["MUS 130"]
    core_candidates = engine.candidates_for("core", {"CS 124"})
    assert "CS 128" in core_candidates and "CS 124" not in core_candidates


def test_total_taken_credits_dedupes(engine):
    assert engine.total_taken_credits(["CS 124", "CS 124", "CS 225"]) == 7.0


def test_unknown_code_contributes_zero_credits(engine):
    """An unknown course must never phantom-count credits."""
    assert engine.catalog.credits_of("XX 999") == 0.0
    assert engine.total_taken_credits(["CS 124", "XX 999"]) == 3.0


def test_credit_override_wins_over_catalog_value(engine):
    """A variable-credit course actually taken for a different amount."""
    assert engine.catalog.credits_of("CS 124") == 3.0
    engine.catalog.credit_overrides = {"CS 124": 1.0}
    assert engine.catalog.credits_of("CS 124") == 1.0
    assert engine.total_taken_credits(["CS 124"]) == 1.0
    # Clearing the override falls back to the catalog value again.
    engine.catalog.credit_overrides = {}
    assert engine.catalog.credits_of("CS 124") == 3.0


def test_credits_filter_caps_consumption_leaving_courses_for_a_later_identical_filter(mini_catalog):
    """Two credits_filter requirements with the same filter: the first must
    only consume as many matches as it needs, leaving enough for the
    second."""
    from catalog.models import Requirement
    from planning.engine import engine_for

    # second CS 400-level credits_filter, identical shape to tech_electives
    Requirement.objects.create(
        requirement_set=mini_catalog, key="advanced_electives", label="Advanced Electives",
        kind="credits_filter", course_filter={"subject": "CS", "level_gte": 400},
        n_required=1, min_credits=3, order=1.5,
    )
    engine = engine_for(mini_catalog)
    # tech_electives needs 2/6cr; 3 CS 4xx courses taken so it could
    # over-consume without the n_required/min_credits cap
    cov = _by_key(engine.coverage({"CS 407", "CS 440", "CS 445"}))
    te = cov["tech_electives"]
    ae = cov["advanced_electives"]
    assert te.complete
    assert len(te.satisfied_by) == 2  # capped at n_required, not all 3
    assert ae.complete  # the leftover course satisfies the second requirement
    assert len(ae.satisfied_by) == 1
    assert set(te.satisfied_by) & set(ae.satisfied_by) == set()  # no double-count


def test_credits_filter_excludes_graduate_courses_via_level_lt(mini_catalog):
    """A credits_filter with level_lt must not count graduate (5xx+) courses
    as undergraduate electives."""
    from catalog.models import Course, Requirement
    from planning.engine import engine_for

    Course.objects.create(code="CS 598", subject="CS", number=598, title="Grad Seminar", credits=3.0)
    Requirement.objects.create(
        requirement_set=mini_catalog, key="ug_electives", label="Undergrad Electives",
        kind="credits_filter", course_filter={"subject": "CS", "level_gte": 400, "level_lt": 500},
        n_required=1, min_credits=3, order=1.5,
    )
    engine = engine_for(mini_catalog)
    cov = _by_key(engine.coverage({"CS 598"}))
    ue = cov["ug_electives"]
    assert not ue.complete
    assert ue.satisfied_by == []


def _add(req_set, **kwargs):
    from catalog.models import Requirement

    return Requirement.objects.create(requirement_set=req_set, order=10, **kwargs)


def test_requirement_with_an_unchecked_rule_is_never_met(mini_catalog):
    from planning.engine import degree_status, engine_for

    mini_catalog.requirements.filter(key="tech_electives").update(unmodeled="One must be a project course.")
    mini_catalog.requirements.filter(key="core").update(note="CS 340 can replace CS 341.")
    taken = {
        "CS 124", "CS 128", "CS 173", "CS 225", "CS 233", "CS 341", "CS 407", "CS 440",
        "PHIL 101", "MUS 130", "RHET 105",
    }
    coverage = engine_for(mini_catalog).coverage(taken)
    cov = _by_key(coverage)
    assert cov["tech_electives"].complete
    assert cov["tech_electives"].status == "unverified"
    assert cov["core"].status == "met"  # advice alone doesn't put it in doubt
    assert cov["language"].status == "unverified"

    verdict = degree_status(coverage, 40, 40)
    assert verdict == {
        "status": "unverified", "incomplete": [], "unverified": ["Technical Electives", "Language Requirement"],
    }
    assert degree_status(coverage, 39, 40)["status"] == "incomplete"
    assert degree_status([cov["core"]], 40, 40)["status"] == "met"


def test_choose_one_list_leaves_extra_courses_for_a_later_filter(mini_catalog):
    from planning.engine import engine_for

    mini_catalog.requirements.filter(key="tech_electives").delete()
    _add(
        mini_catalog, key="group", label="Group", kind="course_list", n_required=1, min_credits=3,
        courses=[{"code": "CS 407", "alts": []}, {"code": "CS 440", "alts": []}],
    )
    _add(
        mini_catalog, key="extra", label="Extra", kind="credits_filter", n_required=1, min_credits=3,
        course_filter={"subject": ["CS", "MATH"], "level_gte": 400},
    )
    engine = engine_for(mini_catalog)

    one = _by_key(engine.coverage({"CS 407"}))
    assert one["group"].complete and one["group"].remaining_courses == []
    assert not one["extra"].complete  # the group pick can't count twice

    two = _by_key(engine.coverage({"CS 407", "CS 440"}))
    assert two["group"].satisfied_by == ["CS 407"]
    assert two["extra"].satisfied_by == ["CS 440"]


def test_filter_does_not_count_the_other_name_of_a_used_course(mini_catalog):
    from planning.engine import engine_for

    mini_catalog.requirements.filter(key="tech_electives").delete()
    _add(
        mini_catalog, key="group", label="Group", kind="course_list", n_required=1,
        courses=[{"code": "CS 407", "alts": ["CS 440"]}],
    )
    _add(
        mini_catalog, key="extra", label="Extra", kind="credits_filter", n_required=1,
        course_filter={"subject": "CS", "level_gte": 400},
    )
    engine = engine_for(mini_catalog)
    assert not _by_key(engine.coverage({"CS 407", "CS 440"}))["extra"].complete
    assert engine.candidates_for("extra", {"CS 407"}) == ["CS 445"]
