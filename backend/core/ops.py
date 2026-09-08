"""Plan-mutation operations and violations — the shared contract.

The same ops schema flows through the agent's `apply_edits` tool, the manual
board endpoint POST /api/plan/edits, PlanEvent rows, and plan_patch SSE frames.
"""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, ValidationError, field_validator

from core.exceptions import MalformedInput
from core.terms import normalize_term

Severity = Literal["hard", "soft"]

# Hard violation types (batch rejected)
UNKNOWN_COURSE = "unknown_course"
DUPLICATE_PLACEMENT = "duplicate_placement"
LOCKED_TERM = "locked_term"
MALFORMED_OP = "malformed_op"
NOT_IN_PLAN = "not_in_plan"
# Soft violation types (apply with warning)
PREREQ_UNMET = "prereq_unmet"
COREQ_UNMET = "coreq_unmet"
OVERLOAD = "overload"
UNDERLOAD = "underload"
NOT_TYPICALLY_OFFERED = "not_typically_offered"
REQUIREMENT_GAP = "requirement_gap"

HARD_TYPES = {UNKNOWN_COURSE, DUPLICATE_PLACEMENT, LOCKED_TERM, MALFORMED_OP, NOT_IN_PLAN}


class Violation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: str
    severity: Severity
    subject: str  # usually a course code or term
    detail: str

    @classmethod
    def hard(cls, type: str, subject: str, detail: str) -> "Violation":
        return cls(type=type, severity="hard", subject=subject, detail=detail)

    @classmethod
    def soft(cls, type: str, subject: str, detail: str) -> "Violation":
        return cls(type=type, severity="soft", subject=subject, detail=detail)


class PlanOp(BaseModel):
    """One atomic edit. Field usage by op:

    - add:          code, term
    - remove:       code, term
    - move:         code, from_term, to_term
    - clear_term:   term
    - reorder:      term, codes[] (exact current codes, in the new order)
    - edit_credits: code, term, credits (the actual credit-hours for a
      variable-credit course as placed; omit/null credits to clear an
      override back to the catalog value). Allowed on a locked term —
      this corrects a historical fact, it doesn't replan anything.
    """

    model_config = ConfigDict(extra="forbid")

    op: Literal["add", "remove", "move", "clear_term", "reorder", "edit_credits"]
    code: Optional[str] = None
    term: Optional[str] = None
    from_term: Optional[str] = None
    to_term: Optional[str] = None
    codes: Optional[list[str]] = None
    credits: Optional[float] = None

    @field_validator("code")
    @classmethod
    def _norm_code(cls, v: Optional[str]) -> Optional[str]:
        return " ".join(v.upper().split()) if v else v

    @field_validator("codes")
    @classmethod
    def _norm_codes(cls, v: Optional[list[str]]) -> Optional[list[str]]:
        return [" ".join(c.upper().split()) for c in v] if v else v

    @field_validator("term", "from_term", "to_term")
    @classmethod
    def _norm_term(cls, v: Optional[str]) -> Optional[str]:
        return normalize_term(v) if v else v

    @field_validator("credits")
    @classmethod
    def _check_credits(cls, v: Optional[float]) -> Optional[float]:
        if v is not None and not (0 <= v <= 20):
            raise ValueError("credits must be between 0 and 20")
        return v

    def structural_check(self) -> Optional[str]:
        """Return an error string if required fields for this op are missing."""
        if self.op in ("add", "remove") and (not self.code or not self.term):
            return f"{self.op} requires code and term"
        if self.op == "move" and (not self.code or not self.from_term or not self.to_term):
            return "move requires code, from_term and to_term"
        if self.op == "move" and self.from_term == self.to_term:
            return "move requires distinct from_term and to_term"
        if self.op == "clear_term" and not self.term:
            return "clear_term requires term"
        if self.op == "reorder" and (not self.term or not self.codes):
            return "reorder requires term and a non-empty codes list"
        if self.op == "edit_credits" and (not self.code or not self.term):
            return "edit_credits requires code and term"
        return None


def parse_ops(raw: object) -> list[PlanOp]:
    if not isinstance(raw, list) or not raw:
        raise MalformedInput("ops must be a non-empty list")
    if len(raw) > 100:
        raise MalformedInput("ops batch too large (max 100)")
    try:
        ops = [PlanOp.model_validate(o) for o in raw]
    except ValidationError as e:
        raise MalformedInput(f"invalid op: {e.errors()[0].get('msg', 'validation error')}") from e
    for op in ops:
        err = op.structural_check()
        if err:
            raise MalformedInput(err)
    return ops


def invert_ops(
    ops: list[PlanOp],
    cleared_courses: dict[str, list[str]],
    prior_order: Optional[dict[int, list[str]]] = None,
    prior_credits: Optional[dict[int, Optional[float]]] = None,
) -> list[dict]:
    """Compute inverse ops at apply time so undo replays rather than re-derives.

    `cleared_courses`: term -> codes clear_term actually removed at that point
    in the batch. `prior_order`: op index -> term's code order immediately
    before a `reorder` applied. `prior_credits`: op index -> the
    credits_override in effect immediately before an `edit_credits` applied
    (None means it had no override). Returned in reverse op order so
    replaying them front-to-back undoes the batch.
    """
    prior_order = prior_order or {}
    prior_credits = prior_credits or {}
    groups: list[list[dict]] = []
    for i, op in enumerate(ops):
        if op.op == "add":
            groups.append([{"op": "remove", "code": op.code, "term": op.term}])
        elif op.op == "remove":
            groups.append([{"op": "add", "code": op.code, "term": op.term}])
        elif op.op == "move":
            groups.append([{"op": "move", "code": op.code, "from_term": op.to_term, "to_term": op.from_term}])
        elif op.op == "clear_term":
            groups.append([{"op": "add", "code": c, "term": op.term} for c in cleared_courses.get(op.term or "", [])])
        elif op.op == "reorder":
            groups.append([{"op": "reorder", "term": op.term, "codes": prior_order.get(i, op.codes or [])}])
        elif op.op == "edit_credits":
            groups.append([{"op": "edit_credits", "code": op.code, "term": op.term, "credits": prior_credits.get(i)}])
    groups.reverse()
    return [entry for group in groups for entry in group]
