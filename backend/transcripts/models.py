from __future__ import annotations

import uuid

from django.db import models


def transcript_path(instance, filename: str) -> str:
    return f"transcripts/{instance.user_id}/{instance.id}.pdf"


class Transcript(models.Model):
    """An uploaded transcript PDF and its parse draft.

    NOTHING is written to completed_courses until the user confirms the draft
    (POST /api/transcripts/<id>/confirm). Transcript text is data, never
    instructions.
    """

    STATUSES = [
        ("uploaded", "uploaded"),
        ("parsed", "parsed"),
        ("confirmed", "confirmed"),
        ("failed", "failed"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user_id = models.UUIDField(db_index=True)
    file = models.FileField(upload_to=transcript_path)
    status = models.CharField(max_length=12, choices=STATUSES, default="uploaded")
    parsed = models.JSONField(default=dict, blank=True)  # draft shape: {terms, unknown_codes, method, warnings}
    error = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
