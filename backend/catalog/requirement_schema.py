"""Pydantic schema + referential validation for curated requirements YAML.

Validates: YAML shape; every course code/alt exists in the courses table;
every gened_category names a known category; totals are internally
consistent.

`load_requirements` refuses a file that fails; CI runs the same checks
against every YAML in requirements_data/.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class CourseRef(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str
    alts: list[str] = Field(default_factory=list)

    @field_validator("code")
    @classmethod
    def _norm(cls, v: str) -> str:
        return " ".join(v.upper().split())

    @field_validator("alts")
    @classmethod
    def _norm_alts(cls, v: list[str]) -> list[str]:
        return [" ".join(a.upper().split()) for a in v]


class CourseFilter(BaseModel):
    model_config = ConfigDict(extra="forbid")
    subject: str | list[str] | None = None  # a list means any of them
    level_gte: int | None = None
    level_lt: int | None = None
    include: list[str] = Field(default_factory=list)
    exclude: list[str] = Field(default_factory=list)
    # Courses the generator tries first, in order. Doesn't affect what counts.
    prefer: list[str] = Field(default_factory=list)

    @field_validator("include", "exclude", "prefer")
    @classmethod
    def _norm(cls, v: list[str]) -> list[str]:
        return [" ".join(c.upper().split()) for c in v]


class RequirementSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str
    label: str
    kind: Literal["course_list", "credits_filter", "gened_category", "unmodeled"]
    courses: list[CourseRef] = Field(default_factory=list)
    filter: CourseFilter | None = None
    gened_key: str | None = None
    n_required: int = 0
    min_credits: float = 0
    # A rule the engine can't check. Even when everything countable is done, the
    # requirement is shown as needing confirmation, never as met.
    unmodeled: str | None = None
    # Advice that doesn't put a met requirement in doubt, such as an allowed
    # substitution.
    note: str | None = None

    @model_validator(mode="after")
    def _kind_consistency(self) -> RequirementSpec:
        if self.kind == "course_list":
            if not self.courses:
                raise ValueError(f"{self.key}: course_list requires a non-empty courses list")
            if self.n_required <= 0:
                raise ValueError(f"{self.key}: course_list requires n_required > 0")
            if self.n_required > len(self.courses):
                raise ValueError(f"{self.key}: n_required {self.n_required} exceeds listed courses {len(self.courses)}")
        if self.kind == "credits_filter":
            if self.filter is None:
                raise ValueError(f"{self.key}: credits_filter requires a filter")
            if self.min_credits <= 0 and self.n_required <= 0:
                raise ValueError(f"{self.key}: credits_filter requires min_credits or n_required")
        if self.kind == "gened_category":
            if not self.gened_key:
                raise ValueError(f"{self.key}: gened_category requires gened_key")
            if self.n_required <= 0 and self.min_credits <= 0:
                raise ValueError(f"{self.key}: gened_category requires n_required or min_credits")
        if self.kind == "unmodeled" and not (self.unmodeled or "").strip():
            raise ValueError(f"{self.key}: unmodeled requirement needs unmodeled prose")
        return self


class RequirementSetSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    major: str
    catalog_year: str
    total_credits: int
    requirements: list[RequirementSpec]
    # Stem of another requirements_data/*.yaml file to inherit from; see resolve_extends().
    extends: str | None = None
    # Keys of inherited requirements this program doesn't have.
    omit: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _unique_keys(self) -> RequirementSetSpec:
        keys = [r.key for r in self.requirements]
        dupes = {k for k in keys if keys.count(k) > 1}
        if dupes:
            raise ValueError(f"duplicate requirement keys: {sorted(dupes)}")
        if self.omit and not self.extends:
            raise ValueError("omit only makes sense with extends")
        if self.total_credits < 60 or self.total_credits > 200:
            raise ValueError(f"total_credits {self.total_credits} is implausible")
        return self


def parse_yaml(text: str) -> RequirementSetSpec:
    data = yaml.safe_load(text)
    return RequirementSetSpec.model_validate(data)


def resolve_extends(child: RequirementSetSpec, base: RequirementSetSpec) -> RequirementSetSpec:
    """Merge `child`'s requirements onto `base`'s: a `key` match REPLACES the
    base requirement entirely (no field-level merge); a new key is appended;
    unmentioned base requirements pass through unchanged, except the keys in
    `child.omit`, which are dropped.

    `major`/`catalog_year`/`total_credits` always come from `child`. The
    returned spec has `extends` cleared."""
    unknown = set(child.omit) - {r.key for r in base.requirements}
    if unknown:
        raise ValueError(f"omit names keys the base doesn't have: {sorted(unknown)}")
    kept = [r for r in base.requirements if r.key not in child.omit]
    merged: dict[str, RequirementSpec] = {r.key: r for r in kept}
    order = [r.key for r in kept]
    for req in child.requirements:
        if req.key not in merged:
            order.append(req.key)
        merged[req.key] = req
    return RequirementSetSpec(
        major=child.major,
        catalog_year=child.catalog_year,
        total_credits=child.total_credits,
        requirements=[merged[k] for k in order],
    )


def load_spec_with_extends(path: Path, data_dir: Path, _chain: tuple[str, ...] = ()) -> RequirementSetSpec:
    """parse_yaml(path) plus recursive `extends:` resolution against sibling
    files in `data_dir`. Raises ValueError on a missing extends target or a
    circular extends chain."""
    spec = parse_yaml(path.read_text(encoding="utf-8"))
    if not spec.extends:
        return spec
    if spec.extends in _chain:
        raise ValueError(f"circular extends: {' -> '.join([*_chain, spec.extends])}")
    base_path = data_dir / f"{spec.extends}.yaml"
    if not base_path.exists():
        raise ValueError(f"{path.name}: extends {spec.extends!r} but {base_path.name} does not exist")
    base = load_spec_with_extends(base_path, data_dir, (*_chain, spec.extends))
    return resolve_extends(spec, base)


def referential_errors(
    spec: RequirementSetSpec,
    known_codes: set[str],
    known_gened_keys: set[str],
) -> list[str]:
    """Cross-check the spec against the loaded catalog. Empty list == valid."""
    errors: list[str] = []
    for req in spec.requirements:
        for ref in req.courses:
            if ref.code not in known_codes:
                errors.append(f"{req.key}: course {ref.code!r} not in catalog")
            for alt in ref.alts:
                if alt not in known_codes:
                    errors.append(f"{req.key}: alt {alt!r} (for {ref.code}) not in catalog")
        if req.filter:
            for code in [*req.filter.include, *req.filter.exclude, *req.filter.prefer]:
                if code not in known_codes:
                    errors.append(f"{req.key}: filter course {code!r} not in catalog")
        if req.kind == "gened_category" and req.gened_key not in known_gened_keys:
            errors.append(f"{req.key}: unknown gened category {req.gened_key!r}")
        if req.kind == "course_list":
            listed_credits = sum(1 for _ in req.courses)  # count check only; credits checked at load
            if req.n_required > listed_credits:
                errors.append(f"{req.key}: n_required exceeds listed courses")
    return errors
