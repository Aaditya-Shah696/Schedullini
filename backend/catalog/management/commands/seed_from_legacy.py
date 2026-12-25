"""Bootstrap the catalog from the v1 Neo4j JSON exports (legacy_data/*.json).

This exists so a fresh checkout works offline immediately; production data
comes from sync_catalog / sync_geneds / sync_gpa. Idempotent.

Usage:
    manage.py seed_from_legacy [--data-dir path/to/legacy_data]
"""

from __future__ import annotations

import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils.text import slugify

from catalog.management.commands.sync_geneds import ensure_categories
from catalog.models import Course, CourseGenEd, GenEdCategory, Major
from catalog.prereq_parser import COURSE_CODE_RE, parse_group_strings

# Not in the v1 export; sync_catalog overwrites these on the first full sweep.
SUPPLEMENTAL_COURSES = [
    {"code": "ECE 313", "title": "Probability with Engrg Applic", "credit": 3, "prereqs": ["MATH 257;MATH 415;MATH 416"], "concurrent": []},
    {"code": "STAT 361", "title": "Probability & Statistics for Computer Science", "credit": 3, "prereqs": ["MATH 231"], "concurrent": []},
    # Cross-listed with MATH 463, which the export has.
    {"code": "STAT 400", "title": "Statistics and Probability I", "credit": 4, "prereqs": ["MATH 231"], "concurrent": []},
    {"code": "ENG 300", "title": "Grainger Engineering Undergraduate Seminar", "credit": 1, "prereqs": [], "concurrent": []},
]

# legacy requirement id -> gened category key (from v1 requirements.json)
LEGACY_GENED_IDS = {
    8: "comp_1",
    9: "adv_comp",
    10: "humanities_arts",
    11: "natural_sci_tech",
    12: "social_behavioral",
    13: "non_western_culture",
    14: "us_minority_culture",
    15: "western_comp_culture",
    16: "quantitative_reasoning",
    17: "language_req",
}


class Command(BaseCommand):
    help = "Seed the catalog from v1 JSON exports"

    def add_arguments(self, parser):
        default_dir = Path(__file__).resolve().parents[3] / "legacy_data"
        parser.add_argument("--data-dir", default=str(default_dir))

    @transaction.atomic
    def handle(self, *args, **opts):
        data_dir = Path(opts["data_dir"])
        if not (data_dir / "courses.json").exists():
            raise CommandError(f"legacy data not found in {data_dir}")

        ensure_categories()
        cats = {c.key: c for c in GenEdCategory.objects.all()}

        created = 0
        for filename in ("courses.json", "geneds.json"):
            for row in _load(data_dir / filename):
                created += int(self._upsert_course(row))
        for row in SUPPLEMENTAL_COURSES:
            created += int(self._upsert_course(row))
        self.stdout.write(f"courses: {Course.objects.count()} total ({created} created)")

        links = 0
        courses_by_code = {c.code: c for c in Course.objects.all()}
        for row in _load(data_dir / "geneds_reqs.json"):
            key = LEGACY_GENED_IDS.get(int(row["req_id"]))
            course = courses_by_code.get(" ".join(str(row["course_code"]).upper().split()))
            if key and course:
                _, was_new = CourseGenEd.objects.get_or_create(course=course, category=cats[key])
                links += int(was_new)
        self.stdout.write(f"gened links: {links} created")

        for row in _load(data_dir / "majors.json"):
            name = row["name"].strip()
            # Concentration variants (no requirement data of their own) are seeded inactive.
            active = name == "Computer Science"
            major, _ = Major.objects.get_or_create(name=name, defaults={"slug": slugify(name), "active": active})
            if major.active != active:  # keeps re-runs in sync, not only first seed
                major.active = active
                major.save(update_fields=["active"])
        self.stdout.write(
            f"majors: {Major.objects.count()} total "
            f"({Major.objects.filter(active=True).count()} active)"
        )
        self.stdout.write(self.style.SUCCESS("seed_from_legacy: done"))

    def _upsert_course(self, row: dict) -> bool:
        code = " ".join(str(row.get("code", "")).upper().split())
        m = COURSE_CODE_RE.fullmatch(code)
        if not m:
            return False
        prereqs, prose = parse_group_strings(row.get("prereqs") or [])
        # "concurrent" uses the same "A;B;C" OR-group format as "prereqs" -- same parser.
        coreqs, _coreq_prose = parse_group_strings(row.get("concurrent") or [])
        credit = row.get("credit")
        _, was_created = Course.objects.get_or_create(
            code=code,
            defaults={
                "subject": m.group(1),
                "number": int(m.group(2)),
                "title": (row.get("title") or code).strip(),
                "credits": float(credit) if credit is not None else 3.0,
                "prereqs": prereqs,
                "prereq_text": "; ".join(prose),
                "coreqs": coreqs,
                "source": "legacy",
            },
        )
        return was_created


def _load(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, list):
        raise CommandError(f"{path.name}: expected a JSON list")
    return data
