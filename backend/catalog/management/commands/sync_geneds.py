"""Load gened category mappings from a CSV export.

CSV format (UIUC gened course dataset export): header row containing at least
`Course` (e.g. "AAS 100") and one column per gened flag, OR the simpler
two-column form `code,category`. Category values map onto GenEdCategory.key.
"""

from __future__ import annotations

import csv
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from catalog.models import Course, CourseGenEd, GenEdCategory

# Canonical categories (keys match the requirements YAML / legacy req ids 8-17)
CATEGORIES = {
    "comp_1": "Composition I",
    "adv_comp": "Advanced Composition",
    "humanities_arts": "Humanities & the Arts",
    "natural_sci_tech": "Natural Sciences & Technology",
    "social_behavioral": "Social & Behavioral Sciences",
    "non_western_culture": "Cultural Studies: Non-Western Cultures",
    "us_minority_culture": "Cultural Studies: US Minority Cultures",
    "western_comp_culture": "Cultural Studies: Western/Comparative Cultures",
    "quantitative_reasoning": "Quantitative Reasoning",
    "language_req": "Language Requirement",
}

# Header aliases seen in the published gened spreadsheet exports.
HEADER_ALIASES = {
    "ACP": "adv_comp",
    "COMP1": "comp_1",
    "HUM": "humanities_arts",
    "NAT": "natural_sci_tech",
    "SBS": "social_behavioral",
    "NW": "non_western_culture",
    "US": "us_minority_culture",
    "WCC": "western_comp_culture",
    "QR": "quantitative_reasoning",
    "LANG": "language_req",
}


class Command(BaseCommand):
    help = "Load gened category mappings from a CSV export"

    def add_arguments(self, parser):
        parser.add_argument("--csv", required=True, help="path to the gened CSV export")

    @transaction.atomic
    def handle(self, *args, **opts):
        path = Path(opts["csv"])
        if not path.exists():
            raise CommandError(f"CSV not found: {path}")

        ensure_categories()
        cats = {c.key: c for c in GenEdCategory.objects.all()}

        linked, missing = 0, []
        with path.open(newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            if reader.fieldnames is None:
                raise CommandError("CSV has no header row")
            fields = [f.strip() for f in reader.fieldnames]
            simple_form = {"code", "category"}.issubset({f.lower() for f in fields})
            for row in reader:
                if simple_form:
                    pairs = [(row.get("code") or row.get("Code") or "", row.get("category") or row.get("Category") or "")]
                else:
                    code = (row.get("Course") or row.get("course") or "").strip()
                    pairs = [
                        (code, HEADER_ALIASES[h])
                        for h in fields
                        if h in HEADER_ALIASES and (row.get(h) or "").strip() not in ("", "0", "no", "False")
                    ]
                for code, category_key in pairs:
                    code = " ".join(code.upper().split())
                    category_key = category_key.strip()
                    if not code or not category_key:
                        continue
                    if category_key not in cats:
                        raise CommandError(f"unknown gened category {category_key!r} for {code}")
                    course = Course.objects.filter(code=code).first()
                    if course is None:
                        missing.append(code)
                        continue
                    _, created = CourseGenEd.objects.get_or_create(course=course, category=cats[category_key])
                    linked += int(created)

        self.stdout.write(self.style.SUCCESS(f"sync_geneds: {linked} new links"))
        if missing:
            uniq = sorted(set(missing))
            self.stdout.write(
                self.style.WARNING(
                    f"{len(uniq)} gened courses not in catalog (run sync_catalog first): "
                    + ", ".join(uniq[:20])
                    + (" …" if len(uniq) > 20 else "")
                )
            )


def ensure_categories() -> None:
    for key, label in CATEGORIES.items():
        GenEdCategory.objects.get_or_create(key=key, defaults={"label": label})
