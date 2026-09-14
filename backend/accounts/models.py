from __future__ import annotations

import uuid
from typing import ClassVar

from django.db import models


class Profile(models.Model):
    """One row per Supabase-authenticated student. `user_id` == auth.uid().

    Requirement set is keyed by (major, catalog_year), not major alone.
    """

    user_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    email = models.EmailField(blank=True, default="")
    major = models.ForeignKey("catalog.Major", null=True, blank=True, on_delete=models.SET_NULL)
    catalog_year = models.CharField(max_length=16, blank=True, default="2024")
    grad_term = models.CharField(max_length=16, blank=True, default="")  # e.g. "Spring 2028"
    start_term = models.CharField(max_length=16, blank=True, default="")
    max_credits = models.FloatField(default=18.0)
    min_credits = models.FloatField(default=12.0)  # full-time floor for the underload check
    preferences = models.JSONField(default=dict, blank=True)  # {key: {"value":..., "why":...}}
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"{self.email or self.user_id}"


class CompletedCourse(models.Model):
    """A course the student has already earned credit for.

    `term` is "" for transfer/AP credit. Written only via explicit user
    confirmation — never directly by parsing.
    """

    SOURCES = (("transcript", "transcript"), ("manual", "manual"), ("conversation", "conversation"))

    profile = models.ForeignKey(Profile, on_delete=models.CASCADE, related_name="completed_courses")
    code = models.CharField(max_length=16)
    term = models.CharField(max_length=16, blank=True, default="")
    source = models.CharField(max_length=16, choices=SOURCES, default="manual")
    created_at = models.DateTimeField(auto_now_add=True)
    # None = use the catalog's credit value; set when a variable-credit course
    # was actually earned for a different amount than the catalog default.
    credits_override = models.FloatField(null=True, blank=True)

    class Meta:
        unique_together = (("profile", "code"),)
        # Keep as a list, not a tuple: `ordering`'s exact container type is part of
        # Django's migration state, and a tuple here would spuriously flag a migration.
        ordering: ClassVar[list[str]] = ["term", "code"]


class DailyUsage(models.Model):
    """Per-user per-day token/cost rollup for budget enforcement. Cost in
    millicents — see ChatThread.cost_millicents."""

    user_id = models.UUIDField(db_index=True)
    date = models.DateField(db_index=True)
    tokens_in = models.BigIntegerField(default=0)
    tokens_out = models.BigIntegerField(default=0)
    cost_millicents = models.BigIntegerField(default=0)

    class Meta:
        unique_together = (("user_id", "date"),)
