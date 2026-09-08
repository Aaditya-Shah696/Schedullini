"""manage.py sweep_expired — expired ConfirmationTokens, stale
ChatThread.run_active locks, and transcript PDFs older than 24h."""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.utils import timezone

from agentchat.models import ChatThread
from planning.models import ConfirmationToken
from transcripts.models import Transcript

pytestmark = pytest.mark.django_db


def _make_token(plan, *, expired: bool, used: bool = False) -> ConfirmationToken:
    delta = timedelta(minutes=-1) if expired else timedelta(minutes=10)
    return ConfirmationToken.objects.create(
        plan=plan,
        kind="apply_edits",
        payload_hash="x",
        payload={},
        expires_at=timezone.now() + delta,
        used=used,
    )


def test_deletes_only_expired_tokens(student):
    _, plan = student
    expired = _make_token(plan, expired=True)
    live = _make_token(plan, expired=False)

    call_command("sweep_expired")

    assert not ConfirmationToken.objects.filter(pk=expired.pk).exists()
    assert ConfirmationToken.objects.filter(pk=live.pk).exists()


def test_reclaims_stale_run_active_but_not_a_fresh_one(student, settings):
    profile, plan = student
    settings.AGENT_TURN_TIMEOUT_SECONDS = 300

    stale = ChatThread.objects.create(
        id=uuid.uuid4(), user_id=profile.user_id, plan=plan,
        run_active=True, run_started_at=timezone.now() - timedelta(seconds=600),
    )
    fresh = ChatThread.objects.create(
        id=uuid.uuid4(), user_id=profile.user_id, plan=plan,
        run_active=True, run_started_at=timezone.now(),
    )

    call_command("sweep_expired")

    stale.refresh_from_db()
    fresh.refresh_from_db()
    assert stale.run_active is False
    assert fresh.run_active is True


def test_dry_run_writes_nothing(student, capsys):
    _, plan = student
    expired = _make_token(plan, expired=True)

    call_command("sweep_expired", "--dry-run")

    assert ConfirmationToken.objects.filter(pk=expired.pk).exists()
    captured = capsys.readouterr()
    assert "would delete/reclaim" in captured.out
    assert "1 expired confirmation token" in captured.out


def test_reports_accurate_counts(student, capsys):
    _, plan = student
    _make_token(plan, expired=True)
    _make_token(plan, expired=True)
    _make_token(plan, expired=False)

    call_command("sweep_expired")

    captured = capsys.readouterr()
    assert "2 expired confirmation token(s)" in captured.out
    assert "0 stale run_active lock(s)" in captured.out


def _make_transcript(user_id, *, age_hours: float, with_file: bool = True) -> Transcript:
    transcript = Transcript.objects.create(user_id=user_id, status="parsed")
    if with_file:
        transcript.file.save("t.pdf", ContentFile(b"%PDF-1.4 fake"), save=True)
    created_at = timezone.now() - timedelta(hours=age_hours)
    Transcript.objects.filter(pk=transcript.pk).update(created_at=created_at)
    transcript.refresh_from_db()
    return transcript


def test_deletes_transcript_files_older_than_24h_but_not_a_fresh_one(student, settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path)
    profile, _ = student
    stale = _make_transcript(profile.user_id, age_hours=25)
    fresh = _make_transcript(profile.user_id, age_hours=1)
    stale_path = stale.file.path

    call_command("sweep_expired")

    stale.refresh_from_db()
    fresh.refresh_from_db()
    assert stale.file.name == ""
    assert fresh.file.name != ""
    import os

    assert not os.path.exists(stale_path)


def test_transcript_sweep_skips_rows_with_no_file(student, settings, tmp_path):
    """A transcript whose file was already deleted (e.g. by confirm) must not
    be reported or touched again."""
    settings.MEDIA_ROOT = str(tmp_path)
    profile, _ = student
    already_cleaned = _make_transcript(profile.user_id, age_hours=48, with_file=False)

    call_command("sweep_expired")

    already_cleaned.refresh_from_db()
    assert already_cleaned.file.name == ""


def test_transcript_sweep_dry_run_writes_nothing(student, settings, tmp_path, capsys):
    settings.MEDIA_ROOT = str(tmp_path)
    profile, _ = student
    stale = _make_transcript(profile.user_id, age_hours=48)

    call_command("sweep_expired", "--dry-run")

    stale.refresh_from_db()
    assert stale.file.name != ""
    captured = capsys.readouterr()
    assert "1 transcript file(s) older than 24h" in captured.out
