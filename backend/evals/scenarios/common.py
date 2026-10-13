from __future__ import annotations

BASE_BOARD = [
    {"op": "add", "code": "CS 128", "term": "Fall 2026"},
    {"op": "add", "code": "CS 173", "term": "Fall 2026"},
    {"op": "add", "code": "MATH 231", "term": "Fall 2026"},
    {"op": "add", "code": "CS 225", "term": "Spring 2027"},
]

COMPLETED_FRESHMAN = [("CS 124", "Spring 2026"), ("MATH 221", "Spring 2026"), ("RHET 105", "Spring 2026")]

COMPLETED_NEAR_GRADUATION = [
    ("CS 100", "Fall 2022"), ("CS 124", "Fall 2022"), ("MATH 221", "Fall 2022"), ("RHET 105", "Fall 2022"),
    ("ECON 102", "Fall 2022"), ("CS 128", "Spring 2023"), ("CS 173", "Spring 2023"), ("MATH 231", "Spring 2023"),
    ("PHYS 211", "Spring 2023"), ("PSYC 100", "Spring 2023"), ("CS 222", "Fall 2023"), ("CS 225", "Fall 2023"),
    ("MATH 241", "Fall 2023"), ("PHYS 212", "Fall 2023"), ("PHIL 101", "Fall 2023"), ("CS 233", "Spring 2024"),
    ("CS 361", "Spring 2024"), ("MATH 257", "Spring 2024"), ("HIST 100", "Spring 2024"), ("ANTH 101", "Spring 2024"),
    ("CS 341", "Fall 2024"), ("CS 374", "Fall 2024"), ("CS 357", "Fall 2024"), ("MUS 130", "Fall 2024"),
    ("CS 421", "Spring 2025"), ("CS 411", "Spring 2025"), ("CS 440", "Spring 2025"), ("ARTH 110", "Spring 2025"),
    ("CS 425", "Fall 2025"), ("CS 427", "Fall 2025"), ("CS 461", "Fall 2025"), ("CS 210", "Spring 2026"),
    ("CS 412", "Spring 2026"),
]

ACCEPT = '<ui_action>The user accepted the staged change. confirm_token="{token}"</ui_action>\n'
REJECT = "<ui_action>The user rejected the staged change.</ui_action>\n"

TRANSCRIPT_DRAFT = {
    "terms": {
        "Fall 2025": ["CS 124", "MATH 221", "RHET 105"],
        "Spring 2026": ["CS 128", "CS 173"],
    },
    "unknown_codes": [],
    "warnings": [],
    "method": "text",
}

TRANSCRIPT_STUDENT = {"start_term": "Fall 2026", "grad_term": "Spring 2029"}
