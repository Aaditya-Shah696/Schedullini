"""Plan validator — the deterministic core's verdict function.

The validator triages rather than gates every mutation: hard violations
(unknown course, locked/completed term, duplicate placement, malformed op)
reject a mutation batch; soft violations (unmet prereq/coreq,
overload/underload, not-typically-offered, requirement gaps) apply with a
warning. Computes violations for a board state; PlanService adds op-level
hard checks and calls this on the hypothetical post-batch state.

All facts come from CatalogIndex/RequirementEngine — no private catalog copies.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Optional

from core import ops as O
from core.exceptions import MalformedInput
from core.ops import Violation
from core.terms import Term, current_term, term_sort_key
from planning.engine import RequirementEngine


@dataclass
class BoardState:
    """A full picture of a student's plan for validation.

    completed: code -> term string (or "" when the term is unknown/transfer).
    planned:   term -> ordered list of codes.
    locked_terms: terms that may not be mutated (completed semesters).
    `is_locked` additionally locks ANY term earlier than `today_term`, whether
    or not it currently holds courses — the past is a record, not a plan.
    """

    completed: dict[str, str] = field(default_factory=dict)
    planned: dict[str, list[str]] = field(default_factory=dict)
    locked_terms: set[str] = field(default_factory=set)
    max_credits: float = 18.0
    min_credits: float = 12.0
    today_term: str = field(default_factory=current_term)

    def is_locked(self, term: str) -> bool:
        return term in self.locked_terms or term_sort_key(term) < term_sort_key(self.today_term)

    def planned_codes(self) -> set[str]:
        return {c for codes in self.planned.values() for c in codes}

    def all_taken(self) -> set[str]:
        return set(self.completed) | self.planned_codes()

    def sorted_terms(self) -> list[str]:
        return sorted(self.planned.keys(), key=term_sort_key)


def validate_board(
    state: BoardState,
    engine: RequirementEngine,
    check_requirements: bool = True,
) -> list[Violation]:
    """All violations for a board state, hard first, deterministic order."""
    violations: list[Violation] = []
    catalog = engine.catalog

    # Malformed term (corrupt/legacy row): flag as hard violation, exclude
    # from the term-sorted passes below.
    terms: list[str] = []
    for term in state.planned:
        try:
            term_sort_key(term)
        except MalformedInput:
            violations.append(Violation.hard(O.MALFORMED_OP, term, f"{term!r} is not a valid term"))
        else:
            terms.append(term)
    terms.sort(key=term_sort_key)

    # --- hard: structural problems in the state itself -----------------------
    seen: dict[str, str] = {}
    for term in terms:
        for code in state.planned[term]:
            if catalog.get(code) is None:
                violations.append(Violation.hard(O.UNKNOWN_COURSE, code, f"{code} is not in the catalog"))
            if code in seen:
                violations.append(
                    Violation.hard(
                        O.DUPLICATE_PLACEMENT, code, f"{code} appears in both {seen[code]} and {term}"
                    )
                )
            elif code in state.completed:
                violations.append(
                    Violation.hard(
                        O.DUPLICATE_PLACEMENT, code, f"{code} is already completed and cannot be planned again"
                    )
                )
            seen.setdefault(code, term)

    # --- soft: prereqs / coreqs ----------------------------------------------
    completed_set = set(state.completed)
    taken_before: set[str] = set(completed_set)
    for term in terms:
        codes = state.planned[term]
        same_or_earlier = taken_before | set(codes)
        for code in codes:
            info = catalog.get(code)
            if info is None:
                continue
            for group in engine.unmet_prereq_groups(code, taken_before):
                violations.append(
                    Violation.soft(
                        O.PREREQ_UNMET,
                        code,
                        f"{code} in {term} needs " + " or ".join(group) + " completed in an earlier term",
                    )
                )
            for group in engine.unmet_coreq_groups(code, same_or_earlier):
                violations.append(
                    Violation.soft(
                        O.COREQ_UNMET,
                        code,
                        f"{code} in {term} needs " + " or ".join(group) + " taken concurrently or earlier",
                    )
                )
        taken_before |= set(codes)

    # --- soft: credit bands ---------------------------------------------------
    for term in terms:
        codes = state.planned[term]
        if not codes:
            continue
        credits = sum(catalog.credits_of(c) for c in codes)
        if credits > state.max_credits:
            violations.append(
                Violation.soft(O.OVERLOAD, term, f"{term} has {credits:g} credits (max {state.max_credits:g})")
            )
        elif credits < state.min_credits and not _is_summer(term):
            violations.append(
                Violation.soft(
                    O.UNDERLOAD, term, f"{term} has {credits:g} credits (full-time minimum {state.min_credits:g})"
                )
            )

    # --- soft: offering patterns ---------------------------------------------
    for term in terms:
        season = Term.parse(term).season.lower()  # already validated above
        for code in state.planned[term]:
            info = catalog.get(code)
            if info is None or not info.typically_offered:
                continue  # unknown pattern -> don't warn
            if info.typically_offered.get(season) is False:
                violations.append(
                    Violation.soft(
                        O.NOT_TYPICALLY_OFFERED,
                        code,
                        f"{code} is not typically offered in the {season} term",
                    )
                )

    # --- soft: requirement gaps ----------------------------------------------
    if check_requirements:
        for progress in engine.coverage(state.all_taken()):
            if progress.computed and not progress.complete:
                needs = []
                if progress.remaining_n > 0:
                    needs.append(f"{progress.remaining_n} course(s)")
                if progress.remaining_credits > 0:
                    needs.append(f"{progress.remaining_credits:g} credit(s)")
                violations.append(
                    Violation.soft(
                        O.REQUIREMENT_GAP,
                        progress.key,
                        f"{progress.label} still needs " + " and ".join(needs),
                    )
                )

    return sorted(violations, key=lambda v: (v.severity != "hard", v.type, v.subject))


def hard_violations(violations: Iterable[Violation]) -> list[Violation]:
    return [v for v in violations if v.severity == "hard"]


def soft_violations(violations: Iterable[Violation]) -> list[Violation]:
    return [v for v in violations if v.severity == "soft"]


def _is_summer(term: str) -> bool:
    return Term.parse(term).season == "Summer"


def apply_ops_to_state(
    state: BoardState,
    ops: list[O.PlanOp],
    cleared_capture: Optional[dict[str, list[str]]] = None,
    reorder_capture: Optional[dict[int, list[str]]] = None,
) -> tuple[BoardState, list[Violation]]:
    """Apply a batch to a copy of `state`, collecting op-level hard violations.

    Returns (new_state, hard_violations); soft analysis runs via
    validate_board. `cleared_capture` records each clear_term's removed codes
    at that point in the sequence, for a correct undo. `reorder_capture`,
    keyed by op index, records the term's code order immediately before each
    `reorder`.
    """
    hard: list[Violation] = []
    planned = {t: list(codes) for t, codes in state.planned.items()}

    def placed_term(code: str) -> Optional[str]:
        for t, codes in planned.items():
            if code in codes:
                return t
        return None

    for i, op in enumerate(ops):
        if op.op == "add":
            if state.is_locked(op.term):
                hard.append(Violation.hard(O.LOCKED_TERM, op.term, f"{op.term} is completed and locked"))
                continue
            existing = placed_term(op.code)
            if existing or op.code in state.completed:
                where = existing or "completed courses"
                hard.append(Violation.hard(O.DUPLICATE_PLACEMENT, op.code, f"{op.code} is already in {where}"))
                continue
            planned.setdefault(op.term, []).append(op.code)
        elif op.op == "remove":
            if state.is_locked(op.term):
                hard.append(Violation.hard(O.LOCKED_TERM, op.term, f"{op.term} is completed and locked"))
                continue
            if op.code not in planned.get(op.term, []):
                hard.append(Violation.hard(O.NOT_IN_PLAN, op.code, f"{op.code} is not planned in {op.term}"))
                continue
            planned[op.term].remove(op.code)
        elif op.op == "move":
            if state.is_locked(op.from_term) or state.is_locked(op.to_term):
                locked = op.from_term if state.is_locked(op.from_term) else op.to_term
                hard.append(Violation.hard(O.LOCKED_TERM, locked, f"{locked} is completed and locked"))
                continue
            if op.code not in planned.get(op.from_term, []):
                hard.append(Violation.hard(O.NOT_IN_PLAN, op.code, f"{op.code} is not planned in {op.from_term}"))
                continue
            if op.code in planned.get(op.to_term, []):
                hard.append(Violation.hard(O.DUPLICATE_PLACEMENT, op.code, f"{op.code} is already in {op.to_term}"))
                continue
            planned[op.from_term].remove(op.code)
            planned.setdefault(op.to_term, []).append(op.code)
        elif op.op == "clear_term":
            if state.is_locked(op.term):
                hard.append(Violation.hard(O.LOCKED_TERM, op.term, f"{op.term} is completed and locked"))
                continue
            if cleared_capture is not None:
                cleared_capture[op.term] = list(planned.get(op.term, []))
            planned[op.term] = []
        elif op.op == "reorder":
            if state.is_locked(op.term):
                hard.append(Violation.hard(O.LOCKED_TERM, op.term, f"{op.term} is completed and locked"))
                continue
            current = planned.get(op.term, [])
            new_order = op.codes or []
            if sorted(current) != sorted(new_order):
                hard.append(
                    Violation.hard(
                        O.MALFORMED_OP, op.term,
                        f"reorder codes for {op.term} must match its current courses exactly",
                    )
                )
                continue
            if reorder_capture is not None:
                reorder_capture[i] = list(current)
            planned[op.term] = list(new_order)
        elif op.op == "edit_credits":
            # No lock check: corrects a historical fact about an already-placed
            # course, doesn't move or replan anything.
            if op.code not in planned.get(op.term, []):
                hard.append(Violation.hard(O.NOT_IN_PLAN, op.code, f"{op.code} is not planned in {op.term}"))

    new_state = BoardState(
        completed=dict(state.completed),
        planned=planned,
        locked_terms=set(state.locked_terms),
        max_credits=state.max_credits,
        min_credits=state.min_credits,
        today_term=state.today_term,
    )
    return new_state, hard
