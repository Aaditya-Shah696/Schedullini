"""Shared fixtures.

House rule: no mocked/stubbed/fake-provider LLM. Live-provider tests are
marked `live_llm`, deselected by default, and FAIL (never skip) when the
selected provider's key is missing.
"""

from __future__ import annotations

import uuid

import pytest
from django.conf import settings
from django.core.management import call_command
from django.db import transaction

from catalog.models import (
    Course,
    CourseGenEd,
    CourseOffering,
    GenEdCategory,
    GradeDistribution,
    Major,
    Requirement,
    RequirementSet,
)


def selected_provider_key() -> tuple[str, str, str]:
    """(provider_name, key_env_var, key_value) for the configured LLM_PROVIDER."""
    provider = settings.LLM_PROVIDER
    if provider == "anthropic":
        return provider, "ANTHROPIC_API_KEY", settings.ANTHROPIC_API_KEY
    return provider, "GEMINI_API_KEY", settings.GEMINI_API_KEY


@pytest.fixture
def require_api_key():
    """For live_llm tests: fail loudly for the SELECTED provider — never skip, never mock."""
    provider, env_var, value = selected_provider_key()
    if not value:
        pytest.fail(
            f"{env_var} is not set. The live agent suite runs against the selected provider "
            f"({provider!r}); the house rule forbids mocking, so absence of the key is a FAILURE. "
            f"Set {env_var} (and LLM_PROVIDER to pick the provider)."
        )


@pytest.fixture(scope="module")
def real_catalog(django_db_setup, django_db_blocker):
    """Seed the real legacy catalog + curated requirements YAML ONCE for
    this module (expensive: ~1300 courses). Committed at a SAVEPOINT inside
    an outer atomic block explicitly rolled back at teardown — per-test
    transactions nest inside it and see the seeded data, but other test
    modules are never polluted. Never touches the dev db.sqlite3 —
    pytest-django points DATABASE_URL at a dedicated test database.

    Uses `with transaction.atomic():` (not manual __enter__/__exit__) so
    __exit__ always runs even if a seed command raises before `yield`,
    guaranteeing the outer transaction rolls back."""
    with django_db_blocker.unblock(), transaction.atomic():
        call_command("seed_from_legacy", verbosity=0)
        call_command("load_requirements", all=True, verbosity=0)
        yield
        transaction.set_rollback(True)


def _course(code, title, credits, prereqs=(), coreqs=(), offered=None, gpa=None):
    """`coreqs`: flat list of codes (each its own OR-group) or pre-grouped
    OR-groups — same shape as `prereqs`."""
    subject, number = code.split()
    coreq_groups = [list(g) if isinstance(g, (list, tuple)) else [g] for g in coreqs]
    course = Course.objects.create(
        code=code,
        subject=subject,
        number=int(number),
        title=title,
        credits=credits,
        prereqs=[list(g) for g in prereqs],
        coreqs=coreq_groups,
        typically_offered=offered or {},
        source="test",
    )
    if gpa is not None:
        GradeDistribution.objects.create(course=course, avg_gpa=gpa, samples=100)
    return course


@pytest.fixture
def mini_catalog(db):
    """A compact, fully deterministic catalog + CS-like requirement set that
    exercises every requirement kind, alts, coreqs, offerings, and GPA data."""
    cats = {}
    for key, label in [
        ("humanities_arts", "Humanities & the Arts"),
        ("social_behavioral", "Social & Behavioral Sciences"),
        ("comp_1", "Composition I"),
    ]:
        cats[key] = GenEdCategory.objects.create(key=key, label=label)

    _course("CS 124", "Intro to CS I", 3)
    _course("CS 128", "Intro to CS II", 3, prereqs=[["CS 124"]])
    _course("CS 173", "Discrete Structures", 3, prereqs=[["CS 124"]])
    _course("MATH 213", "Basic Discrete Mathematics", 3)
    _course("CS 225", "Data Structures", 4, prereqs=[["CS 128"], ["CS 173", "MATH 213"]])
    _course("CS 233", "Computer Architecture", 4, prereqs=[["CS 128"], ["CS 173"]], coreqs=["CS 225"])
    _course("CS 341", "System Programming", 4, prereqs=[["CS 225"], ["CS 233"]])
    _course("CS 407", "Cryptography", 3, prereqs=[["CS 225"]], gpa=3.2)
    _course("CS 440", "Artificial Intelligence", 3, prereqs=[["CS 225"]], gpa=3.4, offered={"fall": True, "spring": True, "summer": False})
    _course("CS 445", "Computational Photography", 3, prereqs=[["CS 225"]], gpa=3.6, offered={"fall": True, "spring": False, "summer": False})
    _course("MATH 221", "Calculus I", 4)
    rhet = _course("RHET 105", "Writing and Research", 4, gpa=3.3)
    hum1 = _course("PHIL 101", "Introduction to Philosophy", 3, gpa=3.5)
    hum2 = _course("MUS 130", "Intro to Music", 3, gpa=3.8)
    soc1 = _course("ECON 102", "Microeconomics", 3, gpa=3.1)

    CourseGenEd.objects.create(course=rhet, category=cats["comp_1"])
    CourseGenEd.objects.create(course=hum1, category=cats["humanities_arts"])
    CourseGenEd.objects.create(course=hum2, category=cats["humanities_arts"])
    CourseGenEd.objects.create(course=soc1, category=cats["social_behavioral"])
    CourseOffering.objects.create(course=Course.objects.get(code="CS 445"), year=2025, season="Fall")

    major = Major.objects.create(name="Computer Science", slug="computer-science")
    req_set = RequirementSet.objects.create(major=major, catalog_year="2024", total_credits=40)
    Requirement.objects.create(
        requirement_set=req_set, key="core", label="CS Core", kind="course_list",
        courses=[
            {"code": "CS 124", "alts": []},
            {"code": "CS 128", "alts": []},
            {"code": "CS 173", "alts": ["MATH 213"]},
            {"code": "CS 225", "alts": []},
            {"code": "CS 233", "alts": []},
            {"code": "CS 341", "alts": []},
        ],
        n_required=6, min_credits=21, order=0,
    )
    Requirement.objects.create(
        requirement_set=req_set, key="tech_electives", label="Technical Electives", kind="credits_filter",
        course_filter={"subject": "CS", "level_gte": 400, "exclude": [], "include": []},
        n_required=2, min_credits=6, order=1,
    )
    Requirement.objects.create(
        requirement_set=req_set, key="humanities", label="Humanities", kind="gened_category",
        gened_key="humanities_arts", n_required=2, min_credits=6, order=2,
    )
    Requirement.objects.create(
        requirement_set=req_set, key="comp_1", label="Composition I", kind="gened_category",
        gened_key="comp_1", n_required=1, min_credits=4, order=3,
    )
    Requirement.objects.create(
        requirement_set=req_set, key="language", label="Language Requirement", kind="unmodeled",
        unmodeled="Third level of a language other than English; usually satisfied in high school.", order=4,
    )
    return req_set


@pytest.fixture
def engine(mini_catalog):
    from planning.engine import engine_for

    return engine_for(mini_catalog)


@pytest.fixture
def student(db, mini_catalog):
    """A profile + active plan with two completed courses."""
    from accounts.models import CompletedCourse, Profile
    from planning import services

    profile = Profile.objects.create(
        user_id=uuid.uuid4(),
        email="student@test.edu",
        major=mini_catalog.major,
        catalog_year="2024",
        start_term="Fall 2026",
        grad_term="Fall 2028",
        max_credits=17,
    )
    CompletedCourse.objects.create(profile=profile, code="CS 124", term="Spring 2026", source="manual")
    CompletedCourse.objects.create(profile=profile, code="MATH 221", term="", source="manual")
    plan = services.get_active_plan(str(profile.user_id))
    return profile, plan


@pytest.fixture
def auth_client(client, student, settings):
    """Django test client pre-wired with the dev-bypass identity header.

    Uses the settings fixture, not os.environ (pytest-django reads settings
    before this conftest imports).
    """
    profile, _ = student
    settings.DEV_AUTH_BYPASS = True
    client.defaults["HTTP_X_DEV_USER_ID"] = str(profile.user_id)
    return client
