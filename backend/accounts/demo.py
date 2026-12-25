"""Public demo: a throwaway sample student per visitor, no sign-up, no LLM.

Off unless DEMO_MODE=1. A demo token is a signed user id that only opens the
paths in DEMO_PATHS, so a visitor can never reach the paid chat or upload a
transcript. Sample students are deleted after DEMO_SESSION_HOURS.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

from django.conf import settings
from django.core import signing
from django.db import transaction
from django.utils import timezone

from accounts.models import CompletedCourse, Profile
from catalog.models import Course, Major
from core.exceptions import MalformedInput
from core.terms import Term, current_term, terms_between

TOKEN_PREFIX = "demo."
DEMO_PATHS = ("/api/me", "/api/plan", "/api/catalog/")
# .invalid is reserved, so this can never be a real student's address.
DEMO_EMAIL = "sample-student@demo.invalid"
DEFAULT_MAJOR = "Computer Science"
FIRST_YEAR = (
    ("CS 124", "MATH 221", "RHET 105", "ENG 100"),
    ("CS 128", "MATH 231", "PHYS 211", "ECON 102"),
)
_signer = signing.TimestampSigner(salt="schedullini.demo")


def make_token(user_id: str) -> str:
    return TOKEN_PREFIX + _signer.sign(user_id)


def verify_demo_token(token: str, path: str) -> str | None:
    """The demo user id, or None if the token or path isn't allowed."""
    if not settings.DEMO_MODE or not token.startswith(TOKEN_PREFIX):
        return None
    if not any(path == p or path.startswith(p.rstrip("/") + "/") for p in DEMO_PATHS):
        return None
    try:
        return _signer.unsign(token[len(TOKEN_PREFIX) :], max_age=timedelta(hours=settings.DEMO_SESSION_HOURS))
    except signing.BadSignature:  # also covers an expired signature
        return None


def demo_student_exists(user_id: str) -> bool:
    """False once a sample student is gone: swept, or lost when a host reset a
    throwaway database. Their token can still be valid."""
    return Profile.objects.filter(user_id=user_id, email=DEMO_EMAIL).exists()


def demo_majors() -> list[str]:
    return list(
        Major.objects.filter(active=True, requirement_sets__isnull=False).distinct().order_by("name").values_list("name", flat=True)
    )


@transaction.atomic
def create_demo_student(major_name: str = "") -> Profile:
    """A sample second-year student with a first year already completed."""
    major = Major.objects.filter(
        name=major_name or DEFAULT_MAJOR, active=True, requirement_sets__isnull=False
    ).first()
    if major is None:
        raise MalformedInput(f"unknown major: {major_name or DEFAULT_MAJOR}")
    delete_expired_demo_students()

    past, start, grad = _demo_terms()
    profile = Profile.objects.create(
        user_id=uuid.uuid4(), email=DEMO_EMAIL, major=major, start_term=start, grad_term=grad, max_credits=18
    )
    known = set(Course.objects.filter(code__in=[c for codes in FIRST_YEAR for c in codes]).values_list("code", flat=True))
    CompletedCourse.objects.bulk_create(
        CompletedCourse(profile=profile, code=code, term=term)
        for term, codes in zip(past, FIRST_YEAR, strict=True)
        for code in codes
        if code in known
    )
    return profile


def delete_expired_demo_students(dry_run: bool = False) -> int:
    from planning.models import Plan  # planning imports accounts

    cutoff = timezone.now() - timedelta(hours=settings.DEMO_SESSION_HOURS)
    expired = Profile.objects.filter(email=DEMO_EMAIL, created_at__lt=cutoff)
    ids = list(expired.values_list("user_id", flat=True))
    if ids and not dry_run:
        Plan.objects.filter(user_id__in=ids).delete()
        expired.delete()
    return len(ids)


def _demo_terms() -> tuple[list[str], str, str]:
    """(the two terms already completed, first term to plan, graduation term)."""
    start = Term.parse(current_term()).next()
    window = terms_between(f"Spring {start.year - 1}", f"Fall {start.year + 4}")
    i = window.index(str(start))
    return window[i - 2 : i], window[i], window[i + 5]
