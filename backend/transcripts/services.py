"""The transcript confirm write path — shared by POST
/api/transcripts/<id>/confirm and the confirm_transcript agent tool. The
only place that writes CompletedCourse rows from a transcript.

NOTHING is written until this runs; parsing never writes course records
directly. This is the security boundary.
"""

from __future__ import annotations

import logging
import uuid

from django.db import transaction

from accounts.models import CompletedCourse
from accounts.services import get_or_create_profile
from core.exceptions import MalformedInput, NotFound
from core.terms import normalize_term
from transcripts.models import Transcript
from transcripts.parser import COURSE_RE

log = logging.getLogger(__name__)


def get_transcript(user_id: str, transcript_id: str) -> Transcript:
    try:
        return Transcript.objects.get(id=uuid.UUID(transcript_id), user_id=user_id)
    except (Transcript.DoesNotExist, ValueError):
        raise NotFound("transcript not found")


@transaction.atomic
def confirm_transcript(user_id: str, transcript_id: str, terms: dict[str, list[str]] | None = None) -> dict:
    """Write the (possibly student-edited) staged course list as
    CompletedCourse rows. `terms` defaults to the transcript's parsed
    draft when omitted.
    """
    transcript = get_transcript(user_id, transcript_id)
    if transcript.status not in ("parsed", "confirmed"):
        raise MalformedInput(f"transcript is {transcript.status}; nothing to confirm")
    terms = terms if terms is not None else transcript.parsed.get("terms", {})

    profile = get_or_create_profile(user_id)
    written, skipped = [], []
    for term, codes in terms.items():
        normalized_term = normalize_term(term) if term else ""
        for code in codes:
            code = " ".join(str(code).upper().split())
            if not COURSE_RE.fullmatch(code):
                skipped.append(code)
                continue
            CompletedCourse.objects.update_or_create(
                profile=profile, code=code, defaults={"term": normalized_term, "source": "transcript"}
            )
            written.append(code)
    transcript.status = "confirmed"
    transcript.save(update_fields=["status"])
    # Delete the file (student PII, no longer needed) outside the
    # transaction so a storage failure can't roll back the confirm.
    if transcript.file:
        transaction.on_commit(lambda: _delete_transcript_file(transcript))
    return {"confirmed": sorted(set(written)), "skipped": skipped}


def _delete_transcript_file(transcript: Transcript) -> None:
    try:
        # update_fields=["file"] only — a bare save=True would clobber
        # concurrent edits to this row.
        transcript.file.delete(save=False)
        transcript.save(update_fields=["file"])
    except Exception:
        # Best-effort; confirm already succeeded. Sweep command retries
        # leftover cleanup.
        log.warning("could not delete transcript file for %s", transcript.pk, exc_info=True)
