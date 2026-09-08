"""Transcript endpoints: upload -> parse -> draft; confirm writes
completed_courses. Confirm is the security boundary — parsing never writes
course records directly. Write path lives in transcripts/services.py."""

from __future__ import annotations

import concurrent.futures

from django.http import JsonResponse
from pydantic import BaseModel, Field

from core.exceptions import MalformedInput
from core.http import api_view, parse_body
from transcripts import services as transcript_services
from transcripts.models import Transcript
from transcripts.parser import build_draft

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
PDF_MAGIC_BYTES = b"%PDF-"
PARSE_TIMEOUT_SECONDS = 30

# Thread pool (not process pool) so DB connections/settings behave
# normally; bounds a slow/hostile PDF to PARSE_TIMEOUT_SECONDS.
_parse_pool = concurrent.futures.ThreadPoolExecutor(max_workers=4, thread_name_prefix="transcript-parse")


@api_view(["POST"])
def upload(request):
    file = request.FILES.get("file")
    if file is None:
        raise MalformedInput("multipart upload with a 'file' field is required")
    if file.size > MAX_UPLOAD_BYTES:
        raise MalformedInput("transcript exceeds the 10 MB limit")
    if not file.name.lower().endswith(".pdf"):
        raise MalformedInput("only PDF transcripts are supported")
    header = file.read(len(PDF_MAGIC_BYTES))
    file.seek(0)
    if header != PDF_MAGIC_BYTES:
        raise MalformedInput("file does not look like a PDF (bad header)")

    transcript = Transcript.objects.create(user_id=request.auth_user_id, file=file)
    future = _parse_pool.submit(build_draft, transcript.file.path, request.auth_user_id)
    try:
        draft = future.result(timeout=PARSE_TIMEOUT_SECONDS)
        transcript.parsed = draft
        transcript.status = "parsed"
        transcript.save(update_fields=["parsed", "status"])
    except concurrent.futures.TimeoutError:
        future.cancel()
        transcript.status = "failed"
        transcript.error = f"parsing exceeded the {PARSE_TIMEOUT_SECONDS}s limit"
        transcript.save(update_fields=["status", "error"])
        raise MalformedInput(f"transcript parsing timed out after {PARSE_TIMEOUT_SECONDS}s") from None
    except Exception as e:
        transcript.status = "failed"
        transcript.error = str(e)
        transcript.save(update_fields=["status", "error"])
        raise MalformedInput(f"could not parse transcript: {e}") from e
    return JsonResponse({"id": str(transcript.id), "status": transcript.status, "draft": draft}, status=201)


@api_view(["GET"])
def detail(request, transcript_id: str):
    transcript = _get(request.auth_user_id, transcript_id)
    return JsonResponse(
        {"id": str(transcript.id), "status": transcript.status, "draft": transcript.parsed, "error": transcript.error}
    )


class ConfirmBody(BaseModel):
    # User-edited draft, e.g. {"Fall 2024": ["CS 124"], "": ["MATH 220"]}
    terms: dict[str, list[str]] = Field(default_factory=dict)


@api_view(["POST"])
def confirm(request, transcript_id: str):
    body = parse_body(request, ConfirmBody)
    result = transcript_services.confirm_transcript(
        request.auth_user_id, transcript_id, terms=body.terms or None
    )
    return JsonResponse(result)


def _get(user_id: str, transcript_id: str) -> Transcript:
    return transcript_services.get_transcript(user_id, transcript_id)
