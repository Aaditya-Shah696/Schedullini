"""The real-data integration test.

The deterministic suite otherwise runs entirely against the synthetic
`mini_catalog` fixture, which is blind to bugs that only appear with real
course data and real profiles. This module seeds the actual legacy catalog
+ curated requirements YAML once per session and exercises
generate/undo/coverage against it.

Marked `real_data` (see pytest.ini) but NOT deselected by default — it is
deterministic (no network, no LLM), just slower than the synthetic suite.
"""

from __future__ import annotations

import uuid

import pytest
from django.core.management import call_command
from django.db import transaction

from accounts.models import CompletedCourse, Profile
from catalog.models import Course, Major
from core.exceptions import ConfirmationRequired, HardViolation
from core.ops import parse_ops
from core.terms import current_term, term_sort_key
from planning import services
from planning.engine import engine_for
from planning.models import PlanCourse
from planning.validator import validate_board

pytestmark = [pytest.mark.real_data, pytest.mark.django_db]


def test_real_catalog_fixture_pattern_rolls_back_on_setup_failure(db, django_db_blocker):
    """Regression: a `with django_db_blocker.unblock(),
    transaction.atomic(): ...; yield` generator that raises BEFORE reaching
    `yield` must not leak anything it wrote."""
    from django.core.management.base import CommandError

    def _broken_setup():
        with django_db_blocker.unblock(), transaction.atomic():
            Course.objects.create(code="ZZ 999", subject="ZZ", number=999, title="should not survive")
            call_command("load_requirements", "requirements_data/does_not_exist.yaml")  # raises CommandError
            yield  # pragma: no cover -- never reached

    gen = _broken_setup()
    with pytest.raises(CommandError):
        next(gen)

    assert not Course.objects.filter(code="ZZ 999").exists()


@pytest.fixture
def cs_major(real_catalog):
    return Major.objects.get(name="Computer Science")


def _profile(major, **kwargs):
    defaults = {
        "user_id": uuid.uuid4(), "email": "realdata@test.edu", "major": major, "catalog_year": "2024", "max_credits": 17,
    }
    defaults.update(kwargs)
    return Profile.objects.create(**defaults)


def _complete(profile, code, term):
    CompletedCourse.objects.create(profile=profile, code=code, term=term, source="manual")


def _generate(user_id, **constraints):
    """Run generate_into_plan, transparently accepting the confirm gate a
    non-empty board triggers (mirrors what the UI/agent do on Accept)."""
    try:
        return services.generate_into_plan(user_id, constraints=constraints or None)
    except ConfirmationRequired as e:
        return services.generate_into_plan(user_id, constraints=constraints or None, confirm_token=e.token)


# --- scenario 1: returning_student -------------------------------------------


def test_returning_student_generates_without_hard_violations(cs_major):
    """A student whose start_term is now in the PAST must not make
    generate_into_plan reject its own output (placing courses into
    now-locked terms). A manually-planned course in a now-locked term must
    survive regeneration untouched (locked_placements)."""
    profile = _profile(cs_major, start_term="Fall 2024", grad_term="Spring 2028")
    for code, term in [
        ("CS 124", "Fall 2024"), ("CS 128", "Spring 2025"),
        ("MATH 221", "Fall 2024"), ("MATH 231", "Spring 2025"),
    ]:
        _complete(profile, code, term)
    plan = services.get_active_plan(str(profile.user_id))
    PlanCourse.objects.create(plan=plan, code="CS 173", term="Spring 2025", position=0)  # locked planned course

    result = _generate(str(profile.user_id))
    assert result["applied"] is True
    generated = result["generated"]

    plan.refresh_from_db()
    engine = engine_for(services.requirement_set_for(profile)[0])
    state = services.board_state_for(plan, profile)
    violations = validate_board(state, engine, check_requirements=True)
    hard = [v for v in violations if v.severity == "hard"]
    assert hard == [], hard

    # The locked planned course is untouched.
    assert "CS 173" in state.planned.get("Spring 2025", [])

    # Nothing was placed before the (clamped) current term.
    ct = current_term()
    for term, codes in state.planned.items():
        if term == "Spring 2025":  # the pre-existing locked placement, not new output
            continue
        if codes:
            assert term_sort_key(term) >= term_sort_key(ct), f"placed into past term {term}: {codes}"

    # every newly-placed course either satisfies prereqs from an earlier term or is recorded as PREREQ_UNMET
    prereq_unmet_subjects = {v.subject for v in violations if v.type == "prereq_unmet"}
    for term in sorted(state.planned, key=term_sort_key):
        for code in state.planned[term]:
            earlier = {c for t, codes in state.planned.items() if term_sort_key(t) < term_sort_key(term) for c in codes}
            earlier |= set(state.completed)
            if not engine.prereqs_met(code, earlier) and code not in prereq_unmet_subjects:
                pytest.fail(f"{code} in {term} has unmet prereqs with no recorded PREREQ_UNMET violation")

    # a gap here (capacity-constrained: 2024 start, fixed 2028 grad) must be explained by unplaced/suggestions, never silently dropped
    gaps = {v.subject for v in violations if v.type == "requirement_gap"}
    if gaps:
        assert generated["unplaced"] or generated["suggestions"], gaps


# --- scenario 2: coverage_consistency -----------------------------------------


def test_coverage_consistency_gaps_are_always_explained(cs_major):
    """engine.coverage / validate_board / the generator's own accounting must
    never silently disagree: any requirement gap left after generation is
    named in unplaced or suggestions (mirrors test_generator.py's synthetic
    property test, against the REAL catalog and REAL requirement YAML)."""
    profile = _profile(cs_major, start_term=current_term(), grad_term="Spring 2031")  # generous runway
    result = _generate(str(profile.user_id))
    generated = result["generated"]

    plan = services.get_active_plan(str(profile.user_id))
    engine = engine_for(services.requirement_set_for(profile)[0])
    state = services.board_state_for(plan, profile)
    coverage = engine.coverage(state.all_taken())
    violations = validate_board(state, engine, check_requirements=True)

    blocking = [v for v in violations if v.type in ("duplicate_placement", "unknown_course", "malformed_op")]
    assert blocking == [], blocking

    incomplete_computed = [p for p in coverage if p.computed and not p.complete]
    if incomplete_computed:
        assert generated["unplaced"] or generated["suggestions"], [p.key for p in incomplete_computed]


# --- scenario 3: elective_split -----------------------------------------------


def test_elective_split_between_tech_and_advanced_electives(cs_major):
    """cs_tech_electives and cs_advanced_electives share an identical filter
    (CS, 400-499) — 8 taken CS 4xx courses must complete BOTH, and no CS 5xx
    course may appear as a candidate for either."""
    cs4xx = list(
        Course.objects.filter(subject="CS", number__gte=400, number__lt=500)
        .exclude(number__in=[400, 401, 402, 403, 421, 491, 497, 499])
        .order_by("number")
        .values_list("code", flat=True)[:8]
    )
    assert len(cs4xx) == 8, "fixture assumption: real catalog has >= 8 non-excluded CS 4xx courses"

    profile = _profile(cs_major)
    for code in cs4xx:
        _complete(profile, code, "")  # transfer-style, term-agnostic

    engine = engine_for(services.requirement_set_for(profile)[0])
    coverage = {p.key: p for p in engine.coverage(set(cs4xx))}
    assert coverage["cs_tech_electives"].complete
    assert coverage["cs_advanced_electives"].complete
    assert set(coverage["cs_tech_electives"].satisfied_by) & set(coverage["cs_advanced_electives"].satisfied_by) == set()

    for key in ("cs_tech_electives", "cs_advanced_electives"):
        candidates = engine.candidates_for(key, set(cs4xx))
        grad_level = [c for c in candidates if (info := engine.catalog.get(c)) and info.number >= 500]
        assert grad_level == [], f"{key} candidate pool leaked graduate courses: {grad_level}"


# --- scenario 4: gened_overlap -------------------------------------------------


def test_gened_overlap_does_not_double_select(cs_major):
    """science_elective (n=1) and natural_sci_tech (n=2) share a gened_key
    (real CS BS 2024 YAML). PHYS 211+212 already satisfy natural_sci_tech's
    n_required=2; science_elective must recognize this instead of demanding
    a 3rd course.

    Out of scope: a course that legitimately carries natural_sci_tech while
    selected for an unrelated requirement (multi-tagged gened courses) —
    this test only covers what these two overlapping requirements would
    claim."""
    from planning.generator import GenerationRequest, select_courses

    profile = _profile(cs_major, start_term=current_term(), grad_term="Spring 2032")
    engine = engine_for(services.requirement_set_for(profile)[0])

    coverage = {p.key: p for p in engine.coverage({"PHYS 211", "PHYS 212"})}
    assert coverage["science_elective"].complete
    assert coverage["natural_sci_tech"].complete
    assert set(coverage["science_elective"].satisfied_by) | set(coverage["natural_sci_tech"].satisfied_by) == {
        "PHYS 211", "PHYS 212",
    }

    # generator selects PHYS 211/212 for cs_foundational_math_science; must not
    # additionally select for science_elective/natural_sci_tech (already complete)
    gen_req = GenerationRequest(start_term=current_term(), grad_term="Spring 2032", max_credits=17)
    selected, _ = select_courses(engine, gen_req)
    assert {"PHYS 211", "PHYS 212"} <= set(selected)


# --- scenario 5: undo_interleaved ----------------------------------------------


def test_undo_interleaved_never_500s(cs_major):
    """(add -> move -> undo -> undo) round-trips cleanly; a manual re-add
    that conflicts with a later undo's assumptions raises a 422
    HardViolation, never an unhandled 500."""
    profile = _profile(cs_major, start_term="Fall 2026", grad_term="Fall 2030")
    user = str(profile.user_id)

    services.apply_batch(user, parse_ops([{"op": "add", "code": "CS 225", "term": "Fall 2026"}]), actor="user")
    services.apply_batch(
        user, parse_ops([{"op": "move", "code": "CS 225", "from_term": "Fall 2026", "to_term": "Spring 2027"}]),
        actor="user",
    )
    services.undo_last(user)
    services.undo_last(user)
    assert services.get_active_plan(user).courses.count() == 0

    services.apply_batch(user, parse_ops([{"op": "add", "code": "CS 225", "term": "Fall 2026"}]), actor="user")
    services.apply_batch(
        user, parse_ops([{"op": "move", "code": "CS 225", "from_term": "Fall 2026", "to_term": "Spring 2027"}]),
        actor="user",
    )
    plan = services.get_active_plan(user)
    # simulate a concurrent out-of-band relocation so the latest event's inverse names a term the course isn't in
    plan.courses.filter(code="CS 225", term="Spring 2027").update(term="Fall 2027")
    with pytest.raises(HardViolation):
        services.undo_last(user)


# --- scenario 6: total_credits -------------------------------------------------


def test_total_credits_reached_or_shortfall_reported(cs_major):
    """The generated plan either reaches the requirement set's total credit
    floor, or reports the exact shortfall via credits_short — never a silent
    under-count."""
    profile = _profile(cs_major, start_term=current_term(), grad_term="Spring 2032")  # 6-year runway
    result = _generate(str(profile.user_id))
    generated = result["generated"]

    plan = services.get_active_plan(str(profile.user_id))
    engine = engine_for(services.requirement_set_for(profile)[0])
    state = services.board_state_for(plan, profile)
    total = engine.total_taken_credits(state.all_taken())
    req_total = engine.req_set.total_credits

    assert "credits_short" in generated
    if total >= req_total:
        assert generated["credits_short"] == 0
    else:
        assert generated["credits_short"] == pytest.approx(req_total - total, abs=0.5)


# --- every curated major ------------------------------------------------------


def test_only_majors_with_their_own_requirements_are_offered(real_catalog):
    """Fourteen CS + X files only extend plain CS, so a student who picked one
    would be told a plan with none of X's courses was complete."""
    offered = Major.objects.filter(active=True).order_by("name").values_list("name", flat=True)
    assert list(offered) == ["Computer Science", "Computer Science + Mathematics"]


def test_every_major_gets_a_complete_full_time_four_year_plan(real_catalog):
    """A new student in any curated major gets every requirement, in order,
    with no part-time semester. CS + Mathematics used to lose CS 450, whose
    prerequisite MATH 285 is not itself a listed requirement."""
    from catalog.models import RequirementSet
    from planning.engine import CatalogIndex
    from planning.generator import GenerationRequest, generate_plan
    from planning.validator import BoardState

    catalog = CatalogIndex.from_db()
    failures = {}
    req_sets = RequirementSet.objects.select_related("major")
    assert req_sets.count() >= 16
    for req_set in req_sets:
        engine = engine_for(req_set, catalog)
        result = generate_plan(engine, GenerationRequest(start_term="Fall 2026", grad_term="Spring 2030"))
        state = BoardState(planned=result["terms"], today_term="Fall 2026")
        accelerator_only = {"CS 400", "CS 401", "CS 402", "CS 403"} & state.planned_codes()
        assert not accelerator_only, req_set.major.name
        problems = [v.detail for v in validate_board(state, engine)] + result["unplaced"]
        if problems or result["engine"] != "cpsat":
            failures[req_set.major.name] = (result["engine"], problems)
    assert failures == {}


def test_cs_math_advanced_electives_are_checked_and_planned(real_catalog):
    """The 18-hour block used to be prose only, so a plan full of introductory
    filler showed no gap."""
    from catalog.models import RequirementSet
    from planning.engine import degree_status
    from planning.generator import GenerationRequest, generate_plan

    engine = engine_for(RequirementSet.objects.get(major__name="Computer Science + Mathematics"))
    keys = [f"adv_group_{n}" for n in range(1, 6)] + ["adv_additional"]
    assert set(keys) <= {p.key for p in engine.coverage(set()) if p.status == "incomplete"}

    result = generate_plan(engine, GenerationRequest(start_term="Fall 2026", grad_term="Spring 2030"))
    taken = {code for codes in result["terms"].values() for code in codes}
    coverage = engine.coverage(taken)
    used = [code for p in coverage if p.key in keys for code in p.satisfied_by]
    assert len(used) == len(set(used)) == 6
    assert sum(engine.catalog.credits_of(code) for code in used) >= 18
    assert not {"MATH 424", "MATH 427"} & taken  # honors courses need consent

    first_term = result["terms"]["Fall 2026"]
    assert not [code for code in first_term if engine.catalog.get(code).number >= 400]

    verdict = degree_status(coverage, engine.total_taken_credits(taken), engine.req_set.total_credits)
    assert verdict["status"] == "unverified"
    assert "Language Requirement" in verdict["unverified"]
    assert any(s.startswith("Not checked: Language Requirement") for s in result["suggestions"])
