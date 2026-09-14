from __future__ import annotations

import uuid
from typing import ClassVar

from django.db import models


class ChatThread(models.Model):
    """One conversation. `tokens_in/out`/`cost_millicents` are rollups for
    budget enforcement. `run_active` serializes turns: one run per thread
    at a time (409 on concurrent send).

    Cost is stored in MILLICENTS (1/1000 cent), not cents, to avoid
    rounding small per-turn costs to $0.00.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user_id = models.UUIDField(db_index=True)
    plan = models.ForeignKey("planning.Plan", null=True, on_delete=models.SET_NULL)
    title = models.CharField(max_length=128, blank=True, default="")
    model = models.CharField(max_length=64, blank=True, default="")  # per-thread override
    run_active = models.BooleanField(default=False)
    # Start time of the active run; lets a stale lock be reclaimed after timeout.
    run_started_at = models.DateTimeField(null=True, blank=True)
    tokens_in = models.BigIntegerField(default=0)
    tokens_out = models.BigIntegerField(default=0)
    cost_millicents = models.BigIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        # List, not tuple: `ordering`'s container type is part of Django's
        # migration state, and a tuple here would spuriously flag a migration.
        ordering: ClassVar[list[str]] = ["-updated_at"]


class ChatMessage(models.Model):
    """One API-level message, stored raw for faithful replay on resume.

    `raw` is the exact content passed to / received from the Messages API
    (including tool_use / tool_result / thinking blocks). `display_text` is the
    human-facing extraction for the transcript UI.
    """

    ROLES = (("user", "user"), ("assistant", "assistant"))

    thread = models.ForeignKey(ChatThread, on_delete=models.CASCADE, related_name="messages")
    role = models.CharField(max_length=12, choices=ROLES)
    raw = models.JSONField()  # content blocks (list) exactly as sent/received
    display_text = models.TextField(blank=True, default="")
    turn_id = models.CharField(max_length=64, blank=True, default="")
    usage = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering: ClassVar[list[str]] = ["id"]
