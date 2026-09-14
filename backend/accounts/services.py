from __future__ import annotations

import uuid

from django.conf import settings
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from accounts.models import CompletedCourse, DailyUsage, Profile
from core.exceptions import BudgetExceeded, MalformedInput, NotFound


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
