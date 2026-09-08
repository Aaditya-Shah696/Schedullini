"""Derive `Course.typically_offered` from recorded offerings.

A season is `true` if the course appeared in any of the last 4 swept years
for that season; each season's window is computed independently across the
whole catalog. A season with zero swept years is OMITTED from the pattern
(unknown), never asserted False. Missing key == unknown to every downstream
consumer (validator/generator/cpsat/search_courses).
"""

from __future__ import annotations

from catalog.models import Course, CourseOffering


def derive_typically_offered() -> int:
    season_windows: dict[str, set[int]] = {}
    for season in ("Fall", "Spring", "Summer"):
        years = set(
            CourseOffering.objects.filter(season=season)
            .order_by("-year")
            .values_list("year", flat=True)
            .distinct()[:4]
        )
        if years:
            season_windows[season] = years

    if not season_windows:
        return 0

    updated = 0
    for course in Course.objects.prefetch_related("offerings"):
        offerings = list(course.offerings.all())
        pattern = {
            season.lower(): any(o.season == season and o.year in years for o in offerings)
            for season, years in season_windows.items()
        }
        if course.typically_offered != pattern:
            course.typically_offered = pattern
            course.save(update_fields=["typically_offered"])
            updated += 1
    return updated
