"""sync_catalog correctness against a recorded XML fixture
(tests/fixtures/course_explorer/). No live network call — the house rule
against mocking is specific to the LLM; this is deterministic
transport-layer plumbing, like Cypress's `cy.intercept` stubs.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from catalog.management.commands import sync_catalog
from catalog.management.commands.sync_geneds import ensure_categories
from catalog.models import Course, CourseGenEd, CourseOffering, GenEdCategory

pytestmark = pytest.mark.django_db

FIXTURES = Path(__file__).parent / "fixtures" / "course_explorer"

URL_MAP = {
    "https://courses.illinois.edu/cisapp/explorer/schedule/2026/fall.xml": "season_fa2026.xml",
    "https://courses.illinois.edu/cisapp/explorer/schedule/2026/fall/CS.xml": "subject_cs_fa2026.xml",
    "https://courses.illinois.edu/cisapp/explorer/schedule/2026/fall/CS/225.xml": "cs225_detail.xml",
    "https://courses.illinois.edu/cisapp/explorer/schedule/2026/fall/CS/233.xml": "cs233_detail.xml",
}


@pytest.fixture(autouse=True)
def fake_fetch(monkeypatch):
    def _fetch(self, url):
        filename = URL_MAP.get(url)
        if filename is None:
            raise AssertionError(f"unexpected fetch: {url}")
        return ET.parse(FIXTURES / filename).getroot()

    monkeypatch.setattr(sync_catalog.Command, "_fetch", _fetch)
    monkeypatch.setattr(sync_catalog.Command, "_last_request", 0.0, raising=False)
    monkeypatch.setattr(sync_catalog.Command, "min_interval", 0.0, raising=False)


def test_upserts_courses_with_parsed_prereqs_coreqs_and_credits():
    call_command("sync_catalog", term="FA2026", subjects="CS")

    cs225 = Course.objects.get(code="CS 225")
    assert cs225.title == "Data Structures"
    assert cs225.credits == 4.0
    assert cs225.prereqs == [["CS 128"], ["CS 173"]]
    assert cs225.source == "course_explorer"

    cs233 = Course.objects.get(code="CS 233")
    assert cs233.prereqs == [["CS 225"]]
    assert cs233.coreqs == [["CS 225"]]  # coreq prose parsed via parse_coreqs

    assert CourseOffering.objects.filter(course=cs225, year=2026, season="Fall").exists()
    assert CourseOffering.objects.filter(course=cs233, year=2026, season="Fall").exists()


def test_gened_categories_parsed_from_explorer_detail_xml():
    """<genEdCategories><category><...genEdAttribute code="..."/> in the
    detail XML gets mapped onto CourseGenEd rows via
    GENED_ATTRIBUTE_ALIASES. An unrecognized attribute code
    (cs233_detail.xml's "9ZZ") must be silently skipped, not crash the
    sync."""
    call_command("sync_catalog", term="FA2026", subjects="CS")

    cs225 = Course.objects.get(code="CS 225")
    cs233 = Course.objects.get(code="CS 233")

    assert set(cs225.geneds.values_list("category__key", flat=True)) == {"quantitative_reasoning"}
    assert set(cs233.geneds.values_list("category__key", flat=True)) == {"western_comp_culture"}


def test_gened_sync_reconciles_explorer_coverable_categories_but_leaves_csv_only_ones():
    """A category Explorer no longer reports for a course (e.g. corrected
    upstream) must be removed on the next sync -- but ONLY among categories
    Explorer actually opines on. language_req (sync_geneds.py's CSV-only
    category, never emitted by Course Explorer) must survive untouched."""
    ensure_categories()
    cats = {c.key: c for c in GenEdCategory.objects.all()}
    course = Course.objects.get_or_create(code="CS 225", defaults={"subject": "CS", "number": 225, "title": "x"})[0]
    CourseGenEd.objects.create(course=course, category=cats["humanities_arts"])  # stale: not in this sweep
    CourseGenEd.objects.create(course=course, category=cats["language_req"])  # CSV-only: must survive

    call_command("sync_catalog", term="FA2026", subjects="CS")

    keys = set(course.geneds.values_list("category__key", flat=True))
    assert keys == {"quantitative_reasoning", "language_req"}  # stale humanities_arts gone, language_req kept


def test_dry_run_writes_no_gened_rows():
    call_command("sync_catalog", term="FA2026", subjects="CS", dry_run=True)
    assert CourseGenEd.objects.count() == 0


def test_idempotent_second_run_updates_not_duplicates():
    call_command("sync_catalog", term="FA2026", subjects="CS")
    assert Course.objects.count() == 2
    assert CourseOffering.objects.count() == 2

    call_command("sync_catalog", term="FA2026", subjects="CS")
    assert Course.objects.count() == 2  # upsert, not duplicate rows
    assert CourseOffering.objects.count() == 2  # get_or_create on offerings too


def test_dry_run_writes_nothing():
    call_command("sync_catalog", term="FA2026", subjects="CS", dry_run=True)
    assert Course.objects.count() == 0
    assert CourseOffering.objects.count() == 0


def test_same_season_disappearance_warns_by_default(capsys):
    """A course offered in Fall of a PRIOR year but absent from this Fall
    sweep is reported — a course offered only in a DIFFERENT season must
    never trigger this."""
    gone = Course.objects.create(code="CS 999", subject="CS", number=999, title="Gone Course")
    CourseOffering.objects.create(course=gone, year=2025, season="Fall")  # same season, prior year -> flagged

    spring_only = Course.objects.create(code="CS 888", subject="CS", number=888, title="Spring Only")
    CourseOffering.objects.create(course=spring_only, year=2026, season="Spring")  # different season -> NOT flagged

    call_command("sync_catalog", term="FA2026", subjects="CS")
    captured = capsys.readouterr()
    assert "CS 999" in captured.err
    assert "CS 888" not in captured.err
    # Warning only, not fatal.


def test_same_season_disappearance_raises_with_strict():
    gone = Course.objects.create(code="CS 999", subject="CS", number=999, title="Gone Course")
    CourseOffering.objects.create(course=gone, year=2025, season="Fall")

    with pytest.raises(CommandError):
        call_command("sync_catalog", term="FA2026", subjects="CS", strict=True)


def test_bad_term_format_raises():
    with pytest.raises(CommandError):
        call_command("sync_catalog", term="Fall2026")


def test_one_subject_fetch_failure_does_not_abort_the_whole_sweep(monkeypatch, capsys):
    """A single subject's fetch exhausting its own retry budget must not
    throw away every other subject's already-committed work. The command
    still exits non-zero, but CS is fully synced and MATH's failure is
    reported, not swallowed."""
    math_url = "https://courses.illinois.edu/cisapp/explorer/schedule/2026/fall/MATH.xml"

    def _fetch(self, url):
        if url == math_url:
            raise CommandError(f"GET {url} -> 202 (retries exhausted)")
        filename = URL_MAP.get(url)
        if filename is None:
            raise AssertionError(f"unexpected fetch: {url}")
        return ET.parse(FIXTURES / filename).getroot()

    monkeypatch.setattr(sync_catalog.Command, "_fetch", _fetch)
    monkeypatch.setattr(sync_catalog.Command, "_last_request", 0.0, raising=False)
    monkeypatch.setattr(sync_catalog.Command, "min_interval", 0.0, raising=False)

    with pytest.raises(CommandError, match="1 subject"):
        call_command("sync_catalog", term="FA2026", subjects="CS,MATH")

    assert Course.objects.filter(code="CS 225").exists()  # CS still fully synced
    captured = capsys.readouterr()
    assert "subject fetch failed for MATH" in captured.err


def test_failed_subject_courses_are_not_reported_as_disappeared(monkeypatch, capsys):
    """A subject that failed to fetch was never actually swept this run --
    its prior-year courses must not be spuriously flagged as 'disappeared'
    just because this sweep never got to look at them."""
    math_url = "https://courses.illinois.edu/cisapp/explorer/schedule/2026/fall/MATH.xml"
    gone = Course.objects.create(code="MATH 999", subject="MATH", number=999, title="Old Math Course")
    CourseOffering.objects.create(course=gone, year=2025, season="Fall")

    def _fetch(self, url):
        if url == math_url:
            raise CommandError(f"GET {url} -> 202 (retries exhausted)")
        filename = URL_MAP.get(url)
        if filename is None:
            raise AssertionError(f"unexpected fetch: {url}")
        return ET.parse(FIXTURES / filename).getroot()

    monkeypatch.setattr(sync_catalog.Command, "_fetch", _fetch)
    monkeypatch.setattr(sync_catalog.Command, "_last_request", 0.0, raising=False)
    monkeypatch.setattr(sync_catalog.Command, "min_interval", 0.0, raising=False)

    with pytest.raises(CommandError, match="1 subject"):
        call_command("sync_catalog", term="FA2026", subjects="CS,MATH")

    captured = capsys.readouterr()
    assert "MATH 999" not in captured.err
