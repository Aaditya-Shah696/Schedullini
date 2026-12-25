from __future__ import annotations

from typing import ClassVar

from django.db import models


class Course(models.Model):
    """One catalog course. `prereqs`: list of OR-groups (lists of codes);
    each group needs >=1 satisfied member. Unparseable prose goes to
    `prereq_text` instead."""

    code = models.CharField(max_length=16, unique=True, db_index=True)
    subject = models.CharField(max_length=8, db_index=True)
    number = models.IntegerField(db_index=True)
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True, default="")
    credits = models.FloatField(default=3.0)
    credits_max = models.FloatField(null=True, blank=True)  # for variable-credit courses
    prereqs = models.JSONField(default=list, blank=True)  # [[code, ...], ...] OR-groups
    prereq_text = models.TextField(blank=True, default="")  # raw prose, unenforceable part
    coreqs = models.JSONField(default=list, blank=True)  # [[code, ...], ...] OR-groups, same shape as prereqs
    typically_offered = models.JSONField(default=dict, blank=True)  # {"fall": true, ...}
    source = models.CharField(max_length=32, default="legacy")
    synced_at = models.DateTimeField(auto_now=True)

    class Meta:
        # List, not tuple: `ordering`'s container type is part of Django's
        # migration state, and a tuple here would spuriously flag a migration.
        ordering: ClassVar[list[str]] = ["subject", "number"]

    def __str__(self) -> str:
        return self.code

    @property
    def level(self) -> int:
        return (self.number // 100) * 100


class CourseOffering(models.Model):
    """One (course, term) record from the Course Explorer schedule."""

    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name="offerings")
    year = models.IntegerField()
    season = models.CharField(max_length=8)  # Spring | Summer | Fall

    class Meta:
        unique_together = (("course", "year", "season"),)
        indexes = (models.Index(fields=["year", "season"]),)


class GenEdCategory(models.Model):
    """A general-education category ('humanities_arts', ...)."""

    key = models.CharField(max_length=48, unique=True)
    label = models.CharField(max_length=128)

    def __str__(self) -> str:
        return self.key


class CourseGenEd(models.Model):
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name="geneds")
    category = models.ForeignKey(GenEdCategory, on_delete=models.CASCADE, related_name="courses")

    class Meta:
        unique_together = (("course", "category"),)


class GradeDistribution(models.Model):
    """Aggregated GPA data (Wade Fagen-Ulmschneider dataset)."""

    course = models.OneToOneField(Course, on_delete=models.CASCADE, related_name="grades")
    avg_gpa = models.FloatField()
    samples = models.IntegerField(default=0)


class Major(models.Model):
    name = models.CharField(max_length=128, unique=True)
    slug = models.SlugField(max_length=128, unique=True)
    # Inactive majors are kept, not deleted, so existing profiles still resolve.
    active = models.BooleanField(default=True)

    def __str__(self) -> str:
        return self.name


class RequirementSet(models.Model):
    """All requirements for (major, catalog_year), loaded from curated YAML."""

    major = models.ForeignKey(Major, on_delete=models.CASCADE, related_name="requirement_sets")
    catalog_year = models.CharField(max_length=16)  # e.g. "2024"
    total_credits = models.IntegerField(default=128)
    source_file = models.CharField(max_length=255, blank=True, default="")
    loaded_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = (("major", "catalog_year"),)

    def __str__(self) -> str:
        return f"{self.major.name} ({self.catalog_year})"


class Requirement(models.Model):
    """One requirement block. `kind` semantics:

    - course_list:    take `n_required` courses / `min_credits` credits from
                      `courses` (each entry {code, alts[]}); n_required == len
                      means "all of"; fewer means "choose", and the
                      generator prefers earlier entries.
    - credits_filter: earn `min_credits` credits (and >= n_required courses)
                      matching `course_filter` {subject? (one or a list), level_gte?, level_lt?,
                      include[], exclude[], prefer[]}.
    - gened_category: n_required courses / min_credits credits carrying the
                      gened category `gened_key`.

    `unmodeled` holds rules the DSL can't express. They are left out of coverage
    math, and a requirement that has any is never reported as met, only as
    needing confirmation. `note` is advice that doesn't affect status.
    """

    KINDS = (
        ("course_list", "course_list"),
        ("credits_filter", "credits_filter"),
        ("gened_category", "gened_category"),
        ("unmodeled", "unmodeled"),
    )

    requirement_set = models.ForeignKey(RequirementSet, on_delete=models.CASCADE, related_name="requirements")
    key = models.CharField(max_length=64)
    label = models.CharField(max_length=255)
    kind = models.CharField(max_length=16, choices=KINDS)
    courses = models.JSONField(default=list, blank=True)  # [{"code": ..., "alts": [...]}]
    course_filter = models.JSONField(default=dict, blank=True)
    gened_key = models.CharField(max_length=48, blank=True, default="")
    n_required = models.IntegerField(default=0)
    min_credits = models.FloatField(default=0)
    unmodeled = models.TextField(blank=True, default="")
    note = models.TextField(blank=True, default="")
    order = models.IntegerField(default=0)

    class Meta:
        unique_together = (("requirement_set", "key"),)
        ordering: ClassVar[list[str]] = ["order", "id"]

    def __str__(self) -> str:
        return f"{self.requirement_set}: {self.key}"
