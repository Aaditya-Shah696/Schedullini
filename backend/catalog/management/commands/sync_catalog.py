"""Full-subject sweep of the UIUC Course Explorer XML API.

Usage:
    manage.py sync_catalog --term FA2026 [--subjects CS,MATH] [--rate 3]
    manage.py sync_catalog --term FA2026 --dry-run   # counts only, no writes
    manage.py sync_catalog --term FA2026 --strict    # disappearance is fatal

Idempotent: upserts `courses`, records `course_offerings`, and re-derives
`typically_offered` after each sweep. Reports (warns by default, fatal with
--strict) when a course offered in the same season in a prior year is
missing from this sweep -- same-season, not all-time, so a Fall-only course
isn't flagged "disappeared" every Spring.
"""

from __future__ import annotations

import re
import time
import xml.etree.ElementTree as ET

import requests
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from catalog.management.commands.sync_geneds import CATEGORIES, ensure_categories
from catalog.models import Course, CourseGenEd, CourseOffering, GenEdCategory
from catalog.prereq_parser import parse_coreqs, parse_prose
from catalog.typically_offered import derive_typically_offered

BASE = "https://courses.illinois.edu/cisapp/explorer/schedule"
TERM_RE = re.compile(r"^(FA|SP|SU)(\d{4})$", re.IGNORECASE)
SEASONS = {"FA": ("fall", "Fall"), "SP": ("spring", "Spring"), "SU": ("summer", "Summer")}

# Course Explorer's detail XML nests gen-ed info as:
#   <genEdCategories><category id="QR">...<ns2:genEdAttributes>
#     <genEdAttribute code="1QR2">Quantitative Reasoning II</genEdAttribute>
#   ...
# The outer <category id="..."> is coarser than our taxonomy (e.g. "CS" =
# Cultural Studies covers both western_comp_culture and non_western_culture);
# the real signal is the inner genEdAttribute `code`.
GENED_ATTRIBUTE_ALIASES = {
    "1FC1": "comp_1",
    "1FC2": "adv_comp",  # inferred from the "1FC1" pairing, not observed live
    "1HP": "humanities_arts",  # Humanities - Hist & Phil
    "1LA": "humanities_arts",  # Humanities - Lit & Arts
    "1PS": "natural_sci_tech",  # Nat Sci & Tech - Phys Sciences
    "1LS": "natural_sci_tech",  # Nat Sci & Tech - Life Sciences
    "1SS": "social_behavioral",  # Social & Beh Sci - Soc Sci
    "1BSC": "social_behavioral",  # Social & Beh Sci - Beh Sci
    "1WCC": "western_comp_culture",  # Cultural Studies - Western/Comparative
    "1NW": "non_western_culture",  # Cultural Studies - Non-Western
    "1US": "us_minority_culture",  # Cultural Studies - US Minority
    "1QR1": "quantitative_reasoning",  # Quantitative Reasoning I
    "1QR2": "quantitative_reasoning",  # Quantitative Reasoning II
}
# language_req has no Explorer equivalent; stays CSV-only (sync_geneds.py) --
# never touched by the reconciliation below.
EXPLORER_COVERABLE_GENED_KEYS = set(GENED_ATTRIBUTE_ALIASES.values())
assert EXPLORER_COVERABLE_GENED_KEYS <= set(CATEGORIES), "GENED_ATTRIBUTE_ALIASES value not in sync_geneds.CATEGORIES"


class Command(BaseCommand):
    help = "Sync the course catalog from the Course Explorer XML API"

    def add_arguments(self, parser):
        parser.add_argument("--term", required=True, help="e.g. FA2026")
        parser.add_argument("--subjects", default="", help="comma-separated subject filter (default: all)")
        parser.add_argument("--rate", type=float, default=3.0, help="max requests/second")
        parser.add_argument("--dry-run", action="store_true", help="fetch and report counts; write nothing")
        parser.add_argument(
            "--strict", action="store_true",
            help="exit non-zero when previously-offered-this-season courses are missing (default: warn only)",
        )

    def handle(self, *args, **opts):
        m = TERM_RE.match(opts["term"].strip())
        if not m:
            raise CommandError("--term must look like FA2026 / SP2027 / SU2026")
        season_key, season_name = SEASONS[m.group(1).upper()]
        year = int(m.group(2))
        subject_filter = {s.strip().upper() for s in opts["subjects"].split(",") if s.strip()}
        dry_run = opts["dry_run"]
        self.min_interval = 1.0 / max(opts["rate"], 0.1)
        self._last_request = 0.0
        if not dry_run:
            ensure_categories()
            self._gened_cats = {c.key: c for c in GenEdCategory.objects.all()}

        season_url = f"{BASE}/{year}/{season_key}.xml"
        root = self._fetch(season_url)
        subjects = [
            (el.get("id"), el.get("href"))
            for el in root.iter("subject")
            if not subject_filter or el.get("id") in subject_filter
        ]
        if not subjects:
            raise CommandError(f"no subjects found at {season_url}")

        seen_codes: set[str] = set()
        failed_subjects: list[str] = []
        created = updated = 0
        for subject_id, href in subjects:
            try:
                sub_root = self._fetch(href)
            except CommandError as e:
                # Don't abort the whole sweep over one flaky subject; already-committed
                # subjects stay written. Reported below; command still exits non-zero.
                self.stderr.write(self.style.WARNING(f"  warn: subject fetch failed for {subject_id}: {e}"))
                failed_subjects.append(subject_id)
                continue
            for course_el in sub_root.iter("course"):
                number = course_el.get("id")
                title = (course_el.text or "").strip()
                detail_href = course_el.get("href")
                code = f"{subject_id} {number}"
                seen_codes.add(code)
                fields, gened_keys = self._fetch_course_fields(code, subject_id, int(number), title, detail_href)
                if dry_run:
                    was_created = not Course.objects.filter(code=code).exists()
                else:
                    was_created = self._upsert_course(code, fields, gened_keys)
                    self._record_offering(code, year, season_name)
                created += int(was_created)
                updated += int(not was_created)
            self.stdout.write(f"  {subject_id}: done")

        if dry_run:
            self.stdout.write(
                self.style.SUCCESS(
                    f"sync_catalog {opts['term']} (DRY RUN): {created} would be created, "
                    f"{updated} would be updated, {len(seen_codes)} seen total"
                )
            )
            return

        derive_typically_offered()

        # Exclude failed subjects so their courses aren't spuriously reported "disappeared".
        swept_subjects = (subject_filter or {s for s, _ in subjects}) - set(failed_subjects)
        missing = self._disappeared(swept_subjects, seen_codes, season_name, year)
        self.stdout.write(self.style.SUCCESS(f"sync_catalog {opts['term']}: {created} created, {updated} updated"))
        if missing:
            message = (
                f"{len(missing)} courses offered in {season_name} in a prior year are missing from "
                f"{opts['term']}: " + ", ".join(sorted(missing)[:25]) + (" …" if len(missing) > 25 else "")
            )
            if opts["strict"]:
                self.stderr.write(self.style.ERROR("ALERT: " + message))
                raise CommandError("courses disappeared from the feed; investigate before relying on this sync")
            self.stderr.write(self.style.WARNING("WARNING: " + message))

        if failed_subjects:
            raise CommandError(
                f"{len(failed_subjects)} subject(s) failed to fetch this sweep and were skipped "
                f"(data already written for every other subject stays committed): {', '.join(sorted(failed_subjects))}. "
                "Re-run the same command — already-synced subjects are idempotent no-ops."
            )

    # -- helpers ---------------------------------------------------------------

    # 202 = Course Explorer regenerating the response server-side; retry
    # shortly (undocumented but reproducible behavior).
    _RETRYABLE_STATUS = (202, 429, 500, 502, 503, 504)
    _FETCH_ATTEMPTS = 6

    def _fetch(self, url: str) -> ET.Element:
        wait = self.min_interval - (time.monotonic() - self._last_request)
        if wait > 0:
            time.sleep(wait)
        for attempt in range(self._FETCH_ATTEMPTS):
            self._last_request = time.monotonic()
            try:
                resp = requests.get(url, timeout=30, headers={"User-Agent": "schedullini-sync/2.0"})
                if resp.status_code == 200:
                    return ET.fromstring(resp.content)
                if resp.status_code in self._RETRYABLE_STATUS:
                    if attempt == self._FETCH_ATTEMPTS - 1:
                        raise CommandError(f"GET {url} -> {resp.status_code} (retries exhausted)")
                    time.sleep(min(30, 2**attempt))
                    continue
                raise CommandError(f"GET {url} -> {resp.status_code}")
            except requests.RequestException as e:
                if attempt == self._FETCH_ATTEMPTS - 1:
                    raise CommandError(f"GET {url} failed: {e}") from e
                time.sleep(2**attempt)
        raise CommandError(f"GET {url}: retries exhausted")

    def _fetch_course_fields(
        self, code: str, subject: str, number: int, title: str, detail_href: str | None
    ) -> tuple[dict, set[str]]:
        """All network I/O for one course happens here, outside any DB
        transaction -- a slow response must never hold a Postgres lock open.

        Returns (course_fields, gened_category_keys) -- geneds are applied
        via CourseGenEd reconciliation in _upsert_course, not a Course field."""
        credits, credits_max, description, prereq_groups, prereq_text, coreq_groups = (
            3.0, None, "", [], "", [],
        )
        gened_keys: set[str] = set()
        if detail_href:
            try:
                detail = self._fetch(detail_href)
                description = (detail.findtext("description") or "").strip()
                credit_text = (detail.findtext("creditHours") or "").strip()
                credits, credits_max = _parse_credit_hours(credit_text)
                prereq_groups, prereq_text = parse_prose(_extract_prereq_sentence(description))
                coreq_groups, _coreq_prose = parse_coreqs(description)
                for attr in detail.iter("genEdAttribute"):
                    key = GENED_ATTRIBUTE_ALIASES.get(attr.get("code") or "")
                    if key:
                        gened_keys.add(key)
            except CommandError:
                self.stderr.write(f"  warn: detail fetch failed for {code}; keeping shallow record")
        fields = {
            "subject": subject,
            "number": number,
            "title": title or code,
            "description": description,
            "credits": credits,
            "credits_max": credits_max,
            "prereqs": prereq_groups,
            "prereq_text": prereq_text,
            "coreqs": coreq_groups,
            "source": "course_explorer",
        }
        return fields, gened_keys

    @transaction.atomic
    def _upsert_course(self, code: str, fields: dict, gened_keys: set[str]) -> bool:
        course, was_created = Course.objects.update_or_create(code=code, defaults=fields)
        if gened_keys:
            self._sync_course_geneds(course, gened_keys)
        return was_created

    def _sync_course_geneds(self, course: Course, category_keys: set[str]) -> None:
        """Reconcile this course's CourseGenEd rows to what Explorer reported
        this sweep, restricted to Explorer-coverable categories -- categories
        set via sync_geneds.py's CSV path (e.g. language_req) are left
        untouched."""
        existing = set(
            CourseGenEd.objects.filter(course=course).values_list("category__key", flat=True)
        )
        to_add = category_keys - existing
        to_remove = (existing & EXPLORER_COVERABLE_GENED_KEYS) - category_keys
        for key in to_add:
            CourseGenEd.objects.get_or_create(course=course, category=self._gened_cats[key])
        if to_remove:
            CourseGenEd.objects.filter(course=course, category__key__in=to_remove).delete()

    def _record_offering(self, code: str, year: int, season: str) -> None:
        course = Course.objects.get(code=code)
        CourseOffering.objects.get_or_create(course=course, year=year, season=season)

    def _disappeared(self, swept_subjects: set[str], seen: set[str], season: str, year: int) -> set[str]:
        """Courses in the swept subjects that were offered in THIS season in
        a prior year but are absent from `seen` this run. Same-season, not
        all-time — a Fall-only course must not "disappear" every Spring."""
        prior = set(
            Course.objects.filter(
                subject__in=swept_subjects,
                offerings__season=season,
                offerings__year__lt=year,
            )
            .values_list("code", flat=True)
            .distinct()
        )
        return prior - seen


def _parse_credit_hours(text: str) -> tuple[float, float | None]:
    nums = [float(n) for n in re.findall(r"\d+(?:\.\d+)?", text or "")]
    if not nums:
        return 3.0, None
    if len(nums) == 1:
        return nums[0], None
    return min(nums), max(nums)


def _extract_prereq_sentence(description: str) -> str:
    m = re.search(r"Prerequisites?:.*?(?:\.|$)", description or "", flags=re.IGNORECASE | re.DOTALL)
    return m.group(0) if m else ""
