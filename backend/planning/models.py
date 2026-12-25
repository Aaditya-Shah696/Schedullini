from __future__ import annotations

import uuid
from typing import ClassVar

from django.db import models


class Plan(models.Model):
    """A student's degree plan. `version` bumps once per applied batch and is
    the optimistic-concurrency guard carried by every API response and patch."""

    user_id = models.UUIDField(db_index=True)
    name = models.CharField(max_length=64, default="My Plan")
    is_active = models.BooleanField(default=True)
    version = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=["user_id"], condition=models.Q(is_active=True), name="one_active_plan_per_user"
            ),
        )

    def __str__(self) -> str:
        return f"Plan {self.pk} v{self.version} ({self.user_id})"


class PlanCourse(models.Model):
    """One placed course. Ordering inside a term is by `position`."""

    plan = models.ForeignKey(Plan, on_delete=models.CASCADE, related_name="courses")
    code = models.CharField(max_length=16)
    term = models.CharField(max_length=16, db_index=True)
    position = models.IntegerField(default=0)
    added_by = models.CharField(max_length=16, default="user")  # user | agent | generator
    # None = use the catalog's credit value; set when a variable-credit course
    # (e.g. Special Topics) was actually taken for a different amount.
    credits_override = models.FloatField(null=True, blank=True)

    class Meta:
        unique_together = (("plan", "code"),)
        # List, not tuple: `ordering`'s container type is part of Django's
        # migration state, and a tuple here would spuriously flag a migration.
        ordering: ClassVar[list[str]] = ["term", "position", "id"]


class PlanEvent(models.Model):
    """One row per *applied batch* — the atomic unit of change, diff cards and
    undo. `inverse_ops` are computed at apply time so undo is a replay."""

    ACTORS = (("user", "user"), ("agent", "agent"), ("system", "system"))

    plan = models.ForeignKey(Plan, on_delete=models.CASCADE, related_name="events")
    actor = models.CharField(max_length=8, choices=ACTORS)
    turn_id = models.CharField(max_length=64, blank=True, default="")
    ops = models.JSONField(default=list)
    inverse_ops = models.JSONField(default=list)
    violations = models.JSONField(default=list)  # soft violations at apply time
    progress_delta = models.JSONField(default=dict, blank=True)  # {newly_satisfied, newly_unverified, newly_unsatisfied}
    plan_version = models.IntegerField()  # version AFTER this batch applied
    undone = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering: ClassVar[list[str]] = ["-plan_version"]


class ConfirmationToken(models.Model):
    """Server-side confirm gate for high-impact mutations. Gating policy
    lives in PlanService; model politeness is not a security boundary."""

    token = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    plan = models.ForeignKey(Plan, on_delete=models.CASCADE, related_name="confirmations")
    kind = models.CharField(max_length=32)  # apply_edits | generate_plan | transcript_confirm
    payload_hash = models.CharField(max_length=64)
    payload = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    used = models.BooleanField(default=False)
