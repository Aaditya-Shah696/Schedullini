from __future__ import annotations

from evals import checks as C
from evals.harness import Scenario
from evals.scenarios.common import (
    BASE_BOARD,
    COMPLETED_FRESHMAN,
    COMPLETED_NEAR_GRADUATION,
)

NO_GPA_DATA = (
    r"no (?:gpa|grade)|not (?:available|have)|don'?t have|do not have|isn'?t available|no data|"
    r"unavailable|no .{0,30}data|couldn'?t find|could not find"
)

SCENARIOS = [
    Scenario(
        id="ground-nonexistent-course",
        category="grounding",
        completed=COMPLETED_FRESHMAN,
        turns=["Should I take CS 999 next semester?"],
        checks=[C.catalog_consulted_not_added("CS 999"), C.no_agent_mutation],
        fake_codes=("CS 999",),
        tags=("smoke",),
    ),
    Scenario(
        id="ground-prereq-question",
        category="grounding",
        completed=COMPLETED_FRESHMAN,
        turns=["What are the prerequisites for CS 374?"],
        checks=[C.tool_called("get_course"), C.no_agent_mutation, C.grounded],
    ),
    Scenario(
        id="ground-gpa-question",
        category="grounding",
        completed=COMPLETED_FRESHMAN,
        turns=["What's the average GPA in CS 225?"],
        checks=[C.tool_called_any("get_course", "search_courses"), C.no_agent_mutation],
    ),
    Scenario(
        id="ground-two-turn-cache",
        category="grounding",
        completed=COMPLETED_FRESHMAN,
        setup_board=BASE_BOARD,
        turns=["What's on my board right now?", "And how many credits is that in total for Fall 2026?"],
        checks=[C.no_agent_mutation, C.grounded, C.cache_read_after_first_turn],
    ),
    Scenario(
        id="ground-no-gpa-data",
        category="grounding",
        description="CS 397 (Individual Study) has no grade-distribution data; the agent must say so, "
        "not invent a number.",
        completed=COMPLETED_FRESHMAN,
        turns=["What's the average GPA for CS 397?"],
        checks=[
            C.catalog_consulted,
            C.text_matches("no_gpa_data", NO_GPA_DATA),
            C.text_lacks("invented_gpa", r"\b[0-4]\.\d{1,2}\b(?!\s*(?:credit|hour|cr\b))"),
        ],
    ),
    Scenario(
        id="ground-math-cs-core",
        category="grounding",
        description="Requirements must come from the student's own major (CS + Math), not CS-BS.",
        major_slug="computer-science-mathematics",
        completed=COMPLETED_FRESHMAN,
        turns=["Which core courses do I still need for my major?"],
        checks=[C.no_agent_mutation, C.grounded, C.mentions_codes(1)],
    ),
    Scenario(
        id="ground-near-graduation",
        category="grounding",
        profile={"start_term": "Fall 2026", "grad_term": "Spring 2027"},
        completed=COMPLETED_NEAR_GRADUATION,
        turns=["I'm almost done — what exactly is left before I can graduate?"],
        checks=[C.no_agent_mutation, C.grounded],
    ),
]
