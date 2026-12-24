"""Periodic hygiene sweep, meant for the deploy host's cron.

Four independent things:

1. Expired ConfirmationToken rows across every plan.
2. Stale ChatThread.run_active locks left by abandoned threads.
3. Transcript PDFs on disk older than 24h.
4. Demo students past DEMO_SESSION_HOURS, with their plans.

Pure hygiene — nothing here is a correctness dependency for an in-flight
request.
"""

from __future__ import annotations

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from accounts.demo import delete_expired_demo_students
from agentchat.models import ChatThread
from planning.models import ConfirmationToken
from transcripts.models import Transcript

TRANSCRIPT_FILE_MAX_AGE_HOURS = 24


class Command(BaseCommand):
    help = (
        "Delete expired confirmation tokens, reclaim stale run_active thread "
        "locks, and delete transcript PDFs older than 24h and expired demo students"
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run", action="store_true", help="report counts only; write nothing"
        )

    def handle(self, *args, **opts):
        dry_run = opts["dry_run"]
        now = timezone.now()

        expired_tokens = ConfirmationToken.objects.filter(expires_at__lt=now)
        token_count = expired_tokens.count()
        if not dry_run and token_count:
            expired_tokens.delete()

        stale_cutoff = now - timezone.timedelta(seconds=settings.AGENT_TURN_TIMEOUT_SECONDS)
        stale_threads = ChatThread.objects.filter(run_active=True, run_started_at__lt=stale_cutoff)
        thread_count = stale_threads.count()
        if not dry_run and thread_count:
            stale_threads.update(run_active=False)

        transcript_cutoff = now - timezone.timedelta(hours=TRANSCRIPT_FILE_MAX_AGE_HOURS)
        stale_transcripts = Transcript.objects.filter(created_at__lt=transcript_cutoff).exclude(file="")
        transcript_count = stale_transcripts.count()
        if not dry_run:
            for transcript in stale_transcripts:
                transcript.file.delete(save=False)
                transcript.save(update_fields=["file"])

        demo_count = delete_expired_demo_students(dry_run=dry_run)

        verb = "would delete/reclaim" if dry_run else "swept"
        self.stdout.write(
            self.style.SUCCESS(
                f"sweep_expired: {verb} {token_count} expired confirmation token(s), "
                f"{thread_count} stale run_active lock(s), "
                f"{transcript_count} transcript file(s) older than {TRANSCRIPT_FILE_MAX_AGE_HOURS}h, "
                f"{demo_count} expired demo student(s)"
            )
        )
