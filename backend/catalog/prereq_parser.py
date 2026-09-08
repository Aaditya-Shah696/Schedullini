"""Prerequisite parsing shared by sync_catalog and seed_from_legacy.

Contract (see Course.prereqs): prereqs are OR-groups (list of code lists);
each group needs >=1 satisfied member. Unresolvable prose is dropped from
`prereqs` and kept in `prereq_text`.
"""

from __future__ import annotations

import re

COURSE_CODE_RE = re.compile(r"\b([A-Z]{2,4})\s+(\d{3})\b")


def normalize_code(raw: str) -> str:
    return " ".join(raw.upper().split())


def parse_group_strings(groups: list[str]) -> tuple[list[list[str]], list[str]]:
    """Parse legacy-format groups: each string is 'A;B;C' meaning A or B or C.

    Returns (enforceable_or_groups, unenforceable_group_texts).
    """
    parsed: list[list[str]] = []
    prose: list[str] = []
    for group in groups or []:
        members = [m.strip().rstrip(".") for m in str(group).split(";") if m.strip()]
        codes: list[str] = []
        enforceable = True
        for member in members:
            m = COURSE_CODE_RE.fullmatch(member.strip())
            if m:
                codes.append(f"{m.group(1)} {m.group(2)}")
            else:
                enforceable = False
        if enforceable and codes:
            parsed.append(codes)
        elif members:
            prose.append(" or ".join(members))
    return parsed, prose


COREQ_RE = re.compile(
    r"(?:credit or )?concurrent (?:registration|enrollment) in\s+(?P<clause>.+?)(?:\.|;|$)",
    re.IGNORECASE | re.DOTALL,
)


def parse_coreqs(text: str) -> tuple[list[list[str]], str]:
    """Parse Course Explorer corequisite prose into OR-groups (same shape as
    `parse_prose`). Handles "credit or concurrent registration in X" and
    "concurrent enrollment in X or Y"; only the matched clause is treated as
    a coreq. A clause that isn't just codes/or/and/commas is returned as
    unenforceable prose instead of a group."""
    text = (text or "").strip()
    if not text:
        return [], ""
    m = COREQ_RE.search(text)
    if not m:
        return [], ""
    clause = m.group("clause").strip().rstrip(".,")
    codes = [f"{s} {n}" for s, n in COURSE_CODE_RE.findall(clause)]
    stripped = COURSE_CODE_RE.sub("", clause)
    stripped = re.sub(r"\b(one of|or|and)\b|[,\s]", "", stripped, flags=re.IGNORECASE)
    if codes and not stripped:
        return [codes], ""
    return [], clause


def parse_prose(text: str) -> tuple[list[list[str]], str]:
    """Best-effort parse of Course Explorer prerequisite prose.

    'Prerequisite: CS 225 and one of CS 233 or CS 240.' →
    groups [['CS 225'], ['CS 233', 'CS 240']]. Sentences whose comprehension
    requires more than codes joined by and/or/commas are kept as raw text.
    """
    text = (text or "").strip()
    if not text:
        return [], ""
    body = re.sub(r"^\s*(One of\s+)?Prerequisites?:\s*", "", text, flags=re.IGNORECASE).strip().rstrip(".")
    groups: list[list[str]] = []
    unparsed: list[str] = []
    for clause in re.split(r"\s+and\s+|;", body, flags=re.IGNORECASE):
        clause = clause.strip().rstrip(".,")
        if not clause:
            continue
        codes = [f"{s} {n}" for s, n in COURSE_CODE_RE.findall(clause)]
        # Enforceable iff clause is only codes/or/comma/'one of'.
        stripped = COURSE_CODE_RE.sub("", clause)
        stripped = re.sub(r"\b(one of|or|and)\b|[,\s]", "", stripped, flags=re.IGNORECASE)
        if codes and not stripped:
            groups.append(codes)
        else:
            unparsed.append(clause)
    return groups, ("; ".join(unparsed) if unparsed else "")
