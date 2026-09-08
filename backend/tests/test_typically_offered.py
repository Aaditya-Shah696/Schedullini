"""A single-season sweep must never assert `False` for a season that has
never been swept — that poisons every placement check for the unswept
season.
"""

from __future__ import annotations

from catalog.models import Course, CourseOffering
from catalog.typically_offered import derive_typically_offered


def _course(code: str) -> Course:
    subject, number = code.split()
    return Course.objects.create(code=code, subject=subject, number=int(number), title=code, credits=3.0)


def test_single_season_sweep_omits_unswept_seasons(db):
    """One FA2026 sweep -> {"fall": True} only; spring/summer are unknown, not False."""
    c = _course("CS 999")
    CourseOffering.objects.create(course=c, year=2026, season="Fall")

    updated = derive_typically_offered()

    c.refresh_from_db()
    assert updated == 1
    assert c.typically_offered == {"fall": True}
    assert "spring" not in c.typically_offered
    assert "summer" not in c.typically_offered


def test_fall_and_spring_sweeps_both_keys_present(db):
    c = _course("CS 998")
    CourseOffering.objects.create(course=c, year=2026, season="Fall")
    CourseOffering.objects.create(course=c, year=2026, season="Spring")

    derive_typically_offered()

    c.refresh_from_db()
    assert c.typically_offered == {"fall": True, "spring": True}
    assert "summer" not in c.typically_offered


def test_course_absent_from_recent_swept_years_is_false(db):
    """A course present in an old swept Fall year but absent from the 4 most
    recent swept Fall years is False for fall (not omitted) — the season WAS
    swept in those years and the course wasn't offered."""
    c = _course("CS 997")
    other = _course("CS 996")
    # 5 swept Fall years via other courses; window is 4 most recent (2023-2026), c only in 2022
    CourseOffering.objects.create(course=c, year=2022, season="Fall")
    for year in (2023, 2024, 2025, 2026):
        CourseOffering.objects.create(course=other, year=year, season="Fall")

    derive_typically_offered()

    c.refresh_from_db()
    assert c.typically_offered == {"fall": False}


def test_course_with_no_offerings_in_a_swept_season_is_false(db):
    """A course with zero offerings of its own is False (not omitted) for any
    season that WAS swept — the sweep just never placed it there."""
    c = _course("CS 995")
    other = _course("CS 994")
    CourseOffering.objects.create(course=other, year=2026, season="Fall")

    derive_typically_offered()

    c.refresh_from_db()
    assert c.typically_offered == {"fall": False}  # fall WAS swept; c just wasn't offered
    other.refresh_from_db()
    assert other.typically_offered == {"fall": True}


def test_no_offerings_anywhere_returns_zero_and_touches_nothing(db):
    _course("CS 993")
    assert derive_typically_offered() == 0
