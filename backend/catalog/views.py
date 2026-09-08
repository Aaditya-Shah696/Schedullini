"""Catalog read API. All catalog reads go through Django (supabase-js is
auth-only)."""

from __future__ import annotations

from django.db.models import Q
from django.http import JsonResponse

from catalog.models import Course, Major
from catalog.serializers import course_detail, course_summary
from core.exceptions import NotFound
from core.http import api_view

MAX_LIMIT = 50


@api_view(["GET"])
def courses(request):
    qs = Course.objects.select_related("grades").prefetch_related("geneds__category")
    query = request.GET.get("q", "").strip()
    if query:
        qs = qs.filter(Q(code__icontains=query) | Q(title__icontains=query))
    subject = request.GET.get("subject", "").strip().upper()
    if subject:
        qs = qs.filter(subject=subject)
    gened = request.GET.get("gened", "").strip()
    if gened:
        qs = qs.filter(geneds__category__key=gened)
    try:
        limit = min(int(request.GET.get("limit", "20")), MAX_LIMIT)
    except ValueError:
        limit = 20
    return JsonResponse({"courses": [course_summary(c) for c in qs.distinct()[:limit]]})


@api_view(["GET"])
def course(request, code: str):
    normalized = " ".join(code.replace("-", " ").upper().split())
    obj = (
        Course.objects.select_related("grades")
        .prefetch_related("geneds__category")
        .filter(code=normalized)
        .first()
    )
    if obj is None:
        raise NotFound(f"course {normalized!r} not found")
    return JsonResponse(course_detail(obj))


@api_view(["GET"])
def majors(request):
    # Hides majors with no requirement data (see Major.active).
    return JsonResponse(
        {
            "majors": [
                {"id": m.pk, "name": m.name, "slug": m.slug}
                for m in Major.objects.filter(active=True).order_by("name")
            ]
        }
    )
