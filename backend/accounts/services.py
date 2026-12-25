from __future__ import annotations

import uuid

from django.conf import settings
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from accounts.models import CompletedCourse, DailyUsage, Profile
from catalog.models import Course, Major
from core.exceptions import BudgetExceeded, MalformedInput, NotFound
from core.terms import current_term, normalize_term, term_sort_key


def get_or_create_profile(user_id: str, email: str = "") -> Profile:
    profile, _ = Profile.objects.get_or_create(user_id=uuid.UUID(user_id), defaults={"email": email})
    return profile


def profile_dict(profile: Profile) -> dict:
    return {
        "user_id": str(profile.user_id),
        "email": profile.email,
        "major": profile.major.name if profile.major else None,
        "catalog_year": profile.catalog_year,
        "grad_term": profile.grad_term or None,
        "start_term": profile.start_term or None,
        "max_credits": profile.max_credits,
        "preferences": profile.preferences or {},
    }


def chat_available() -> bool:
    """Whether the AI advisor has a key. Everything else works without one."""
    key = settings.ANTHROPIC_API_KEY if settings.LLM_PROVIDER == "anthropic" else settings.GEMINI_API_KEY
    return bool(key)


def completed_list(profile: Profile) -> list[dict]:
    return [{"code": c.code, "term": c.term} for c in profile.completed_courses.all()]


@transaction.atomic
def save_details(
    user_id: str,
    *,
    major: str,
    start_term: str,
    grad_term: str,
    max_credits: float,
    completed: dict[str, str],
    transcript_id: str = "",
) -> Profile:
    """The details form: sets the profile and replaces the completed courses
    ({code: term}, "" for transfer or AP credit). `transcript_id` names the
    upload that filled the form in, if any; saving confirms it."""
    from transcripts.services import (  # imports this module
        confirm_transcript,
        get_transcript,
    )

    profile = get_or_create_profile(user_id)
    chosen = Major.objects.filter(name=major, active=True).first()
    if chosen is None:
        raise MalformedInput(f"unknown major: {major}")
    start, grad = normalize_term(start_term), normalize_term(grad_term)
    if term_sort_key(grad) < term_sort_key(start):
        raise MalformedInput("graduation can't come before the first term to plan")
    if not 6 <= max_credits <= 24:
        raise MalformedInput("credits per term must be between 6 and 24")

    courses = {" ".join(code.upper().split()): normalize_term(term) if term else "" for code, term in completed.items()}
    existing = {c.code: c for c in profile.completed_courses.all()}
    on_transcript: set[str] = set()
    if transcript_id:
        draft = get_transcript(user_id, transcript_id).parsed or {}
        on_transcript = {code for codes in draft.get("terms", {}).values() for code in codes}
    # A transcript can hold courses the catalog lacks; those may stay.
    known = set(Course.objects.filter(code__in=courses).values_list("code", flat=True))
    known |= existing.keys() | on_transcript
    unknown = sorted(courses.keys() - known)
    if unknown:
        raise MalformedInput(f"not in the catalog: {', '.join(unknown)}")
    future = sorted({t for t in courses.values() if t and term_sort_key(t) > term_sort_key(current_term())})
    if future:
        raise MalformedInput(f"{', '.join(future)} hasn't happened yet; add those courses to the board instead")

    profile.major, profile.start_term, profile.grad_term, profile.max_credits = chosen, start, grad, max_credits
    profile.save()
    profile.completed_courses.exclude(code__in=courses).delete()
    if transcript_id:
        by_term: dict[str, list[str]] = {}
        for code in courses.keys() & on_transcript - existing.keys():
            by_term.setdefault(courses[code], []).append(code)
        confirm_transcript(user_id, transcript_id, terms=by_term)
    for code, term in courses.items():
        if code not in existing and code not in on_transcript:
            CompletedCourse.objects.create(profile=profile, code=code, term=term, source="manual")
        elif code in existing and existing[code].term != term:
            existing[code].term = term
            existing[code].save(update_fields=["term"])
    return profile


def check_daily_budget(user_id: str, projected: int = 0) -> None:
    """Raise BudgetExceeded when the user is over today's token budget.

    `projected` adds the current turn's not-yet-persisted usage, so a
    mid-turn check can catch an over-budget turn before it finishes.
    """
    usage = DailyUsage.objects.filter(user_id=uuid.UUID(user_id), date=timezone.localdate()).first()
    used = (usage.tokens_in + usage.tokens_out if usage else 0) + projected
    if used >= settings.DAILY_TOKEN_BUDGET:
        raise BudgetExceeded(
            "daily token budget reached; try again tomorrow",
            used=used,
            budget=settings.DAILY_TOKEN_BUDGET,
        )


def set_completed_course_credits(user_id: str, code: str, credits: float | None) -> CompletedCourse:
    """Correct the credit-hours for an already-completed variable-credit
    course (e.g. Special Topics). `credits=None` clears the override back
    to the catalog value. The only writer of CompletedCourse.credits_override
    — mirrors transcripts.services.confirm_transcript being the only writer
    of CompletedCourse rows themselves."""
    if credits is not None and not (0 <= credits <= 20):
        raise MalformedInput("credits must be between 0 and 20")
    try:
        course = CompletedCourse.objects.get(profile__user_id=uuid.UUID(user_id), code=code)
    except CompletedCourse.DoesNotExist:
        raise NotFound(f"{code} is not a completed course on this profile")
    course.credits_override = credits
    course.save(update_fields=["credits_override"])
    return course


@transaction.atomic
def record_usage(user_id: str, tokens_in: int, tokens_out: int, cost_millicents: int) -> None:
    row, _ = DailyUsage.objects.get_or_create(user_id=uuid.UUID(user_id), date=timezone.localdate())
    DailyUsage.objects.filter(pk=row.pk).update(
        tokens_in=F("tokens_in") + tokens_in,
        tokens_out=F("tokens_out") + tokens_out,
        cost_millicents=F("cost_millicents") + cost_millicents,
    )
