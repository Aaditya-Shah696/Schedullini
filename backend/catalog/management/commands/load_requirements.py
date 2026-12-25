"""Load curated requirements YAML into the database, with validation.

Usage:
    manage.py load_requirements requirements_data/cs_bs_2024.yaml
    manage.py load_requirements --all                # every YAML in requirements_data/
    manage.py load_requirements --all --check-only   # CI gate: validate, load nothing

Refuses to load a file with schema or referential errors. A file that adds no
requirements to the one it extends is loaded but its major stays inactive: it
would only show students another major's requirements.
"""

from __future__ import annotations

from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils.text import slugify

from catalog.management.commands.sync_geneds import ensure_categories
from catalog.models import Course, GenEdCategory, Major, Requirement, RequirementSet
from catalog.requirement_schema import (
    load_spec_with_extends,
    parse_yaml,
    referential_errors,
)

DATA_DIR = Path(__file__).resolve().parents[3] / "requirements_data"


class Command(BaseCommand):
    help = "Load curated requirements YAML (validated) into the database"

    def add_arguments(self, parser):
        parser.add_argument("paths", nargs="*", help="YAML file paths")
        parser.add_argument("--all", action="store_true", help="load every YAML in requirements_data/")
        parser.add_argument("--check-only", action="store_true", help="validate without writing")

    def handle(self, *args, **opts):
        paths = [Path(p) for p in opts["paths"]]
        if opts["all"]:
            paths.extend(sorted(DATA_DIR.glob("*.yaml")))
        if not paths:
            raise CommandError("give YAML paths or --all")

        ensure_categories()
        known_codes = set(Course.objects.values_list("code", flat=True))
        known_geneds = set(GenEdCategory.objects.values_list("key", flat=True))

        failures = 0
        for path in paths:
            try:
                spec = load_spec_with_extends(path, DATA_DIR)
                has_own_requirements = bool(parse_yaml(path.read_text(encoding="utf-8")).requirements)
            except Exception as e:  # noqa: BLE001 - pydantic/yaml/extends errors — report per file, keep going
                self.stderr.write(self.style.ERROR(f"{path.name}: schema error: {e}"))
                failures += 1
                continue
            errors = referential_errors(spec, known_codes, known_geneds)
            if errors:
                for err in errors:
                    self.stderr.write(self.style.ERROR(f"{path.name}: {err}"))
                failures += 1
                continue
            if opts["check_only"]:
                self.stdout.write(self.style.SUCCESS(f"{path.name}: valid ({len(spec.requirements)} requirements)"))
                continue
            self._load(spec, path.name, active=has_own_requirements)
            hidden = "" if has_own_requirements else ", hidden: no requirements of its own"
            self.stdout.write(self.style.SUCCESS(f"{path.name}: loaded {spec.major} ({spec.catalog_year}{hidden})"))

        if failures:
            raise CommandError(f"{failures} file(s) failed validation")

    @transaction.atomic
    def _load(self, spec, source_file: str, *, active: bool) -> None:
        major, _ = Major.objects.get_or_create(
            name=spec.major, defaults={"slug": slugify(spec.major), "active": active}
        )
        if major.active != active:
            major.active = active
            major.save(update_fields=["active"])
        req_set, _ = RequirementSet.objects.update_or_create(
            major=major,
            catalog_year=spec.catalog_year,
            defaults={"total_credits": spec.total_credits, "source_file": source_file},
        )
        # Full replace: YAML is the source of truth for this set.
        req_set.requirements.all().delete()
        for order, req in enumerate(spec.requirements):
            Requirement.objects.create(
                requirement_set=req_set,
                key=req.key,
                label=req.label,
                kind=req.kind,
                courses=[c.model_dump() for c in req.courses],
                course_filter=req.filter.model_dump() if req.filter else {},
                gened_key=req.gened_key or "",
                n_required=req.n_required,
                min_credits=req.min_credits,
                unmodeled=req.unmodeled or "",
                note=req.note or "",
                order=order,
            )
