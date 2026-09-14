"""Canonical academic-term handling.

A term is the string "<Season> <Year>", e.g. "Fall 2026". Seasons order
Spring < Summer < Fall within a year. All plan/board/validator code goes
through this module so term math lives in exactly one place.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime

from core.exceptions import MalformedInput

SEASONS = ("Spring", "Summer", "Fall")
_SEASON_INDEX = {s: i for i, s in enumerate(SEASONS)}
_TERM_RE = re.compile(r"^(Spring|Summer|Fall)\s+(\d{4})$", re.IGNORECASE)


@dataclass(frozen=True, order=True)
class Term:
    year: int
    season_index: int

    @property
    def season(self) -> str:
        return SEASONS[self.season_index]

    def __str__(self) -> str:
        return f"{self.season} {self.year}"

    @classmethod
    def parse(cls, raw: str) -> Term:
        if not isinstance(raw, str):
            raise MalformedInput(f"term must be a string, got {type(raw).__name__}")
        m = _TERM_RE.match(raw.strip())
        if not m:
            raise MalformedInput(f"invalid term {raw!r}; expected e.g. 'Fall 2026'")
        season = m.group(1).capitalize()
        return cls(year=int(m.group(2)), season_index=_SEASON_INDEX[season])

    def next(self, include_summer: bool = False) -> Term:
        if include_summer:
            if self.season_index == len(SEASONS) - 1:
                return Term(self.year + 1, 0)
            return Term(self.year, self.season_index + 1)
        if self.season == "Spring" or self.season == "Summer":
            return Term(self.year, _SEASON_INDEX["Fall"])
        return Term(self.year + 1, _SEASON_INDEX["Spring"])


def normalize_term(raw: str) -> str:
    """Return the canonical spelling ('Fall 2026') or raise MalformedInput."""
    return str(Term.parse(raw))


def term_sort_key(raw: str) -> tuple[int, int]:
    t = Term.parse(raw)
    return (t.year, t.season_index)


def terms_between(start: str, end_grad_term: str, include_summer: bool = False) -> list[str]:
    """Enrollable terms from `start` through `end_grad_term`, inclusive.

    Empty when the graduation term sorts before `start`.
    """
    cur, end = Term.parse(start), Term.parse(end_grad_term)
    if not include_summer and cur.season == "Summer":
        cur = cur.next(include_summer=False)
    out: list[str] = []
    while cur <= end:
        out.append(str(cur))
        cur = cur.next(include_summer=include_summer)
        if len(out) > 40:  # safety: ~20 years of terms
            raise MalformedInput(f"term range {start!r}..{end_grad_term!r} is implausibly long")
    return out


def current_term(today: date | None = None) -> str:
    """The academic term containing (or next following) `today`."""
    # This module stays framework-agnostic (no Django import); UTC matches
    # the project's TIME_ZONE setting, so this lines up with timezone.localdate().
    d = today or datetime.now(UTC).date()
    if d.month <= 5:
        return f"Spring {d.year}"
    if d.month <= 7:
        return f"Summer {d.year}"
    return f"Fall {d.year}"


def grad_term_from_date(raw: str) -> str:
    """Accepts 'YYYY-MM', 'YYYY-MM-DD', ISO datetimes, or a term string."""
    raw = (raw or "").strip()
    if _TERM_RE.match(raw):
        return normalize_term(raw)
    m = re.match(r"^(\d{4})-(\d{2})", raw)
    if not m:
        raise MalformedInput(f"invalid graduation date {raw!r}; expected 'YYYY-MM' or a term like 'Spring 2028'")
    year, month = int(m.group(1)), int(m.group(2))
    season = "Spring" if month <= 5 else ("Summer" if month <= 7 else "Fall")
    return f"{season} {year}"
