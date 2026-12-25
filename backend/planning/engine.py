"""RequirementEngine — the one coverage/eligibility engine.

Consumed by the validator, get_degree_progress, and the generator.

Counting rules:
- Major-side requirements (course_list, credits_filter) single-count: a course
  is allocated to the first requirement (in YAML order) it satisfies.
- Gened categories multi-count freely (a course may carry HUM and NW at once).
- Pure `unmodeled` requirements are excluded from coverage math and returned
  with computed=False; the agent surfaces their prose verbally.
- `complete` only means the countable part is done. A requirement that also has
  an `unmodeled` rule gets status "unverified", never "met".
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from accounts.models import Profile
from catalog.models import Course, Requirement, RequirementSet
from planning.models import Plan


@dataclass(frozen=True)
class CourseInfo:
    code: str
    subject: str
    number: int
    title: str
    credits: float
    prereqs: tuple[tuple[str, ...], ...]  # OR-groups, enforceable only
    prereq_text: str
    coreqs: tuple[tuple[str, ...], ...]  # OR-groups, same semantics as prereqs
    geneds: frozenset[str]
    typically_offered: dict
    avg_gpa: float | None

    @property
    def level(self) -> int:
        return (self.number // 100) * 100


class CatalogIndex:
    """In-memory snapshot of the catalog for one engine run."""

    def __init__(self, courses: dict[str, CourseInfo], credit_overrides: dict[str, float] | None = None):
        self.courses = courses
        # code -> credits, for placements where the catalog's generic value
        # (e.g. a variable-credit "Special Topics" course) doesn't match what
        # was actually taken. Set per-student; see credit_overrides_for().
        self.credit_overrides = dict(credit_overrides or {})

    @classmethod
    def from_db(cls) -> CatalogIndex:
        qs = Course.objects.prefetch_related("geneds__category").select_related("grades")
        courses: dict[str, CourseInfo] = {}
        for c in qs:
            grades = getattr(c, "grades", None)
            courses[c.code] = CourseInfo(
                code=c.code,
                subject=c.subject,
                number=c.number,
                title=c.title,
                credits=c.credits or 0.0,
                prereqs=tuple(tuple(g) for g in (c.prereqs or [])),
                prereq_text=c.prereq_text or "",
                coreqs=tuple(tuple(g) for g in (c.coreqs or [])),
                geneds=frozenset(g.category.key for g in c.geneds.all()),
                typically_offered=c.typically_offered or {},
                avg_gpa=grades.avg_gpa if grades else None,
            )
        return cls(courses)

    def get(self, code: str) -> CourseInfo | None:
        return self.courses.get(code)

    def credits_of(self, code: str, default: float = 0.0) -> float:
        """Credits for `code`, or `default` when unknown to this snapshot.
        Never guess a nonzero default — would silently inflate credit totals
        for a typo'd or since-removed course. Checks credit_overrides first."""
        if code in self.credit_overrides:
            return self.credit_overrides[code]
        info = self.courses.get(code)
        return info.credits if info else default


@dataclass
class ReqProgress:
    key: str
    label: str
    kind: str
    computed: bool
    needed_n: int
    needed_credits: float
    satisfied_by: list[str] = field(default_factory=list)
    remaining_n: int = 0
    remaining_credits: float = 0.0
    remaining_courses: list[dict] = field(default_factory=list)  # course_list only
    candidate_count: int = 0
    unmodeled: str = ""
    note: str = ""

    @property
    def complete(self) -> bool:
        """The countable part is done. See `status` before telling a student so."""
        return self.computed and self.remaining_n <= 0 and self.remaining_credits <= 0

    @property
    def status(self) -> str:
        if self.computed and not self.complete:
            return "incomplete"
        return "met" if self.computed and not self.unmodeled else "unverified"

    def to_dict(self) -> dict:
        return {
            "key": self.key,
            "label": self.label,
            "kind": self.kind,
            "computed": self.computed,
            "needed": {"courses": self.needed_n, "credits": self.needed_credits},
            "satisfied_by": self.satisfied_by,
            "remaining": {"courses": self.remaining_n, "credits": self.remaining_credits},
            "remaining_courses": self.remaining_courses,
            "candidate_count": self.candidate_count,
            "complete": self.complete,
            "status": self.status,
            "unmodeled_note": self.unmodeled,
            "note": self.note,
        }


def degree_status(coverage: Iterable[ReqProgress], credits: float, required_credits: float) -> dict:
    """One verdict for the whole degree: "incomplete" if a checked rule isn't
    met, "unverified" if the rest can't be checked here, otherwise "met"."""
    coverage = list(coverage)
    incomplete = [p.label for p in coverage if p.status == "incomplete"]
    unverified = [p.label for p in coverage if p.status == "unverified"]
    if incomplete or credits < required_credits:
        status = "incomplete"
    else:
        status = "unverified" if unverified else "met"
    return {"status": status, "incomplete": incomplete, "unverified": unverified}


class RequirementEngine:
    def __init__(self, requirement_set: RequirementSet, catalog: CatalogIndex):
        self.req_set = requirement_set
        self.catalog = catalog
        self.requirements: list[Requirement] = list(requirement_set.requirements.all())
        # Equivalence map from the curated alts: alt code -> canonical code, both ways.
        self._equiv: dict[str, set[str]] = {}
        for req in self.requirements:
            for entry in req.courses or []:
                group = {entry["code"], *entry.get("alts", [])}
                for member in group:
                    self._equiv.setdefault(member, set()).update(group)

    # -- equivalence -----------------------------------------------------------

    def equivalents(self, code: str) -> set[str]:
        return self._equiv.get(code, {code}) | {code}

    def expand_taken(self, taken: Iterable[str]) -> set[str]:
        """Taken codes plus their declared equivalents (for prereq checks)."""
        out: set[str] = set()
        for code in taken:
            out |= self.equivalents(code)
        return out

    # -- eligibility -----------------------------------------------------------

    def prereqs_met(self, code: str, taken_before: set[str]) -> bool:
        info = self.catalog.get(code)
        if info is None:
            return False
        expanded = self.expand_taken(taken_before)
        return all(any(member in expanded for member in group) for group in info.prereqs)

    def unmet_prereq_groups(self, code: str, taken_before: set[str]) -> list[list[str]]:
        info = self.catalog.get(code)
        if info is None:
            return []
        expanded = self.expand_taken(taken_before)
        return [list(g) for g in info.prereqs if not any(m in expanded for m in g)]

    def unmet_coreq_groups(self, code: str, same_or_earlier: set[str]) -> list[list[str]]:
        """Same OR-group semantics as unmet_prereq_groups, but against
        same-or-earlier taken/planned courses (a coreq may be concurrent)."""
        info = self.catalog.get(code)
        if info is None:
            return []
        expanded = self.expand_taken(same_or_earlier)
        return [list(g) for g in info.coreqs if not any(m in expanded for m in g)]

    # -- filters ---------------------------------------------------------------

    def filter_matches(self, req: Requirement, code: str) -> bool:
        f = req.course_filter or {}
        if code in (f.get("exclude") or []):
            return False
        if code in (f.get("include") or []):
            return True
        info = self.catalog.get(code)
        if info is None:
            return False
        subjects = f.get("subject")
        if subjects and info.subject not in ([subjects] if isinstance(subjects, str) else subjects):
            return False
        if f.get("level_gte") is not None and info.number < f["level_gte"]:
            return False
        return not (f.get("level_lt") is not None and info.number >= f["level_lt"])

    def filter_candidates(self, req: Requirement) -> list[str]:
        f = req.course_filter or {}
        out = [
            info.code
            for info in self.catalog.courses.values()
            if self.filter_matches(req, info.code)
        ]
        for code in f.get("include") or []:
            if code not in out:
                out.append(code)
        return sorted(out)

    def gened_candidates(self, req: Requirement) -> list[str]:
        key = req.gened_key
        return sorted(info.code for info in self.catalog.courses.values() if key in info.geneds)

    # -- coverage --------------------------------------------------------------

    def coverage(self, taken: Iterable[str]) -> list[ReqProgress]:
        """Coverage of all requirements by `taken` (completed + planned codes)."""
        taken_set = {c for c in taken}
        used_major: set[str] = set()  # single-count pool for major-side requirements
        out: list[ReqProgress] = []

        for req in self.requirements:
            if req.kind == "unmodeled":
                out.append(
                    ReqProgress(
                        key=req.key, label=req.label, kind=req.kind, computed=False,
                        needed_n=0, needed_credits=0, unmodeled=req.unmodeled, note=req.note,
                    )
                )
                continue

            if req.kind == "course_list":
                satisfied, remaining_entries = [], []
                credits = 0.0
                for entry in req.courses:
                    # A "choose n" list leaves its extra courses for later requirements.
                    if len(satisfied) >= req.n_required and credits >= req.min_credits:
                        break
                    group = {entry["code"], *entry.get("alts", [])}
                    matched = sorted(group & taken_set)
                    if matched:
                        satisfied.append(matched[0])
                        used_major.add(matched[0])
                        credits += self.catalog.credits_of(matched[0])
                    else:
                        # Enriched with title/credits/prereqs_met/typically_offered
                        # to avoid a get_course round-trip per remaining code.
                        info = self.catalog.get(entry["code"])
                        remaining_entries.append(
                            {
                                "code": entry["code"],
                                "alts": entry.get("alts", []),
                                "title": info.title if info else None,
                                "credits": info.credits if info else None,
                                "prereqs_met": self.prereqs_met(entry["code"], taken_set) if info else None,
                                "typically_offered": dict(info.typically_offered) if info else {},
                            }
                        )
                if len(satisfied) >= req.n_required and credits >= req.min_credits:
                    remaining_entries = []
                candidates = [e["code"] for e in remaining_entries]
                out.append(
                    ReqProgress(
                        key=req.key, label=req.label, kind=req.kind, computed=True,
                        needed_n=req.n_required, needed_credits=req.min_credits,
                        satisfied_by=satisfied,
                        remaining_n=max(0, req.n_required - len(satisfied)),
                        remaining_credits=max(0.0, req.min_credits - credits),
                        remaining_courses=remaining_entries,
                        candidate_count=len(candidates),
                        unmodeled=req.unmodeled, note=req.note,
                    )
                )

            elif req.kind == "credits_filter":
                # Consume only what's needed (higher level first) so a repeated
                # filter later still has courses left.
                eligible = sorted(
                    (c for c in taken_set if not self.equivalents(c) & used_major and self.filter_matches(req, c)),
                    key=lambda c: (-(info.number if (info := self.catalog.get(c)) else 0), c),
                )
                matched: list[str] = []
                credits = 0.0
                for c in eligible:
                    if len(matched) >= req.n_required and credits >= req.min_credits:
                        break
                    matched.append(c)
                    credits += self.catalog.credits_of(c)
                used_major.update(matched)
                candidates = [c for c in self.filter_candidates(req) if not self.equivalents(c) & taken_set]
                out.append(
                    ReqProgress(
                        key=req.key, label=req.label, kind=req.kind, computed=True,
                        needed_n=req.n_required, needed_credits=req.min_credits,
                        satisfied_by=sorted(matched),
                        remaining_n=max(0, req.n_required - len(matched)),
                        remaining_credits=max(0.0, req.min_credits - credits),
                        candidate_count=len(candidates),
                        unmodeled=req.unmodeled, note=req.note,
                    )
                )

            elif req.kind == "gened_category":
                matched = sorted(
                    c for c in taken_set
                    if (info := self.catalog.get(c)) and req.gened_key in info.geneds
                )
                credits = sum(self.catalog.credits_of(c) for c in matched)
                candidates = [c for c in self.gened_candidates(req) if c not in taken_set]
                out.append(
                    ReqProgress(
                        key=req.key, label=req.label, kind=req.kind, computed=True,
                        needed_n=req.n_required, needed_credits=req.min_credits,
                        satisfied_by=matched,
                        remaining_n=max(0, req.n_required - len(matched)),
                        remaining_credits=max(0.0, req.min_credits - credits),
                        candidate_count=len(candidates),
                        unmodeled=req.unmodeled, note=req.note,
                    )
                )

        return out

    def total_taken_credits(self, taken: Iterable[str]) -> float:
        return sum(self.catalog.credits_of(c) for c in set(taken))

    def candidates_for(self, req_key: str, taken: Iterable[str]) -> list[str]:
        """Untaken courses that could fill a requirement (before prereq filtering)."""
        req = next((r for r in self.requirements if r.key == req_key), None)
        if req is None or req.kind == "unmodeled":
            return []
        taken_set = set(taken)
        if req.kind == "course_list":
            out: list[str] = []
            for entry in req.courses:
                group = {entry["code"], *entry.get("alts", [])}
                if not group & taken_set:
                    out.extend(sorted(group & self.catalog.courses.keys()) or [entry["code"]])
            return out
        if req.kind == "credits_filter":
            return [c for c in self.filter_candidates(req) if not self.equivalents(c) & taken_set]
        return [c for c in self.gened_candidates(req) if c not in taken_set]


def credit_overrides_for(plan: Plan | None = None, profile: Profile | None = None) -> dict[str, float]:
    """code -> credits_override, merged across a plan's placed courses and a
    profile's completed courses (a code lives in at most one of the two)."""
    out: dict[str, float] = {}
    if plan is not None:
        out.update(plan.courses.exclude(credits_override__isnull=True).values_list("code", "credits_override"))
    if profile is not None:
        out.update(
            profile.completed_courses.exclude(credits_override__isnull=True).values_list("code", "credits_override")
        )
    return out


def engine_for(
    requirement_set: RequirementSet,
    catalog: CatalogIndex | None = None,
    plan: Plan | None = None,
    profile: Profile | None = None,
) -> RequirementEngine:
    catalog = catalog or CatalogIndex.from_db()
    if plan is not None or profile is not None:
        catalog.credit_overrides = credit_overrides_for(plan, profile)
    return RequirementEngine(requirement_set, catalog)
