"""Load average-GPA data from the Wade Fagen-Ulmschneider uiuc dataset.

Usage:
    manage.py sync_gpa [--csv path]   # downloads the published CSV by default

Writes in CHUNK_SIZE-row transactions, not one big transaction, to avoid
holding SQLite's single writer lock for the whole multi-minute run.
"""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from pathlib import Path

import requests
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from catalog.models import Course, GradeDistribution

DATASET_URL = "https://raw.githubusercontent.com/wadefagen/datasets/master/gpa/uiuc-gpa-dataset.csv"
CHUNK_SIZE = 1000

# grade column -> grade points
GRADE_POINTS = {
    "A+": 4.0, "A": 4.0, "A-": 3.67,
    "B+": 3.33, "B": 3.0, "B-": 2.67,
    "C+": 2.33, "C": 2.0, "C-": 1.67,
    "D+": 1.33, "D": 1.0, "D-": 0.67,
    "F": 0.0,
}


class Command(BaseCommand):
    help = "Sync grade distributions (avg GPA per course)"

    def add_arguments(self, parser):
        parser.add_argument("--csv", default="", help="local CSV path (skips download)")
        parser.add_argument(
            "--chunk-size", type=int, default=CHUNK_SIZE, help="rows committed per transaction"
        )

    def handle(self, *args, **opts):
        if opts["csv"]:
            text = Path(opts["csv"]).read_text(encoding="utf-8-sig")
        else:
            resp = requests.get(DATASET_URL, timeout=120)
            if resp.status_code != 200:
                raise CommandError(f"download failed: {resp.status_code}")
            text = resp.text

        totals: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])  # code -> [points, count]
        reader = csv.DictReader(io.StringIO(text))
        for row in reader:
            subject = (row.get("Subject") or "").strip().upper()
            number = (row.get("Number") or "").strip()
            if not subject or not number:
                continue
            code = f"{subject} {number}"
            for grade, points in GRADE_POINTS.items():
                try:
                    n = float(row.get(grade) or 0)
                except ValueError:
                    n = 0
                totals[code][0] += points * n
                totals[code][1] += n

        chunk_size = opts["chunk_size"]
        rows = [(code, points, count) for code, (points, count) in totals.items() if count > 0]
        updated, skipped = 0, 0
        for start in range(0, len(rows), chunk_size):
            with transaction.atomic():
                for code, points, count in rows[start : start + chunk_size]:
                    course = Course.objects.filter(code=code).first()
                    if course is None:
                        skipped += 1
                        continue
                    GradeDistribution.objects.update_or_create(
                        course=course, defaults={"avg_gpa": points / count, "samples": int(count)}
                    )
                    updated += 1

        self.stdout.write(self.style.SUCCESS(f"sync_gpa: {updated} courses updated, {skipped} not in catalog"))
