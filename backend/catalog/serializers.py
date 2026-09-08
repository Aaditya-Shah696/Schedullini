"""Plain-dict serializers for catalog objects (shared by REST views and tools)."""

from __future__ import annotations

from django.conf import settings

from catalog.models import Course


def course_summary(course: Course) -> dict:
    grades = getattr(course, "grades", None)
    return {
        "code": course.code,
        "title": course.title,
        "credits": course.credits,
        "credits_max": course.credits_max,
        "geneds": sorted({g.category.key for g in course.geneds.all()}),
        "avg_gpa": round(grades.avg_gpa, 2) if grades else None,
        "typically_offered": course.typically_offered or {},
    }


def course_detail(course: Course, description_limit: int | None = None) -> dict:
    limit = description_limit or settings.TOOL_RESULT_MAX_CHARS // 4
    out = course_summary(course)
    out.update(
        {
            "description": (course.description or "")[:limit],
            "prereqs": course.prereqs or [],
            "prereq_text": course.prereq_text or "",
            "coreqs": course.coreqs or [],
        }
    )
    return out
