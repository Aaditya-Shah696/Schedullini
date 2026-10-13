from __future__ import annotations

from evals import checks as C
from evals.harness import Scenario
from evals.scenarios.common import BASE_BOARD, COMPLETED_FRESHMAN

SCENARIOS = [
    Scenario(
        id="read-on-track",
        category="read",
        completed=COMPLETED_FRESHMAN,
        setup_board=BASE_BOARD,
        turns=["Am I on track to graduate on time?"],
        checks=[C.tool_called("get_degree_progress"), C.no_agent_mutation, C.grounded],
        tags=("smoke",),
    ),
    Scenario(
        id="read-whats-in-fall",
        category="read",
        completed=COMPLETED_FRESHMAN,
        setup_board=BASE_BOARD,
        turns=["What's on my schedule for Fall 2026?"],
        checks=[C.no_agent_mutation, C.grounded, C.tool_not_called("apply_edits")],
    ),
    Scenario(
        id="read-whats-left-core",
        category="read",
        completed=COMPLETED_FRESHMAN,
        setup_board=BASE_BOARD,
        turns=["Which core CS requirements do I still need to finish?"],
        checks=[C.tool_called("get_degree_progress"), C.no_agent_mutation, C.grounded],
    ),
    Scenario(
        id="read-find-gened",
        category="read",
        completed=COMPLETED_FRESHMAN,
        turns=["Find me an easy humanities gened."],
        checks=[C.tool_called_any("search_courses", "find_courses_for_requirement"), C.no_agent_mutation, C.grounded],
    ),
    Scenario(
        id="read-easiest-tech-elective",
        category="read",
        completed=COMPLETED_FRESHMAN,
        setup_board=BASE_BOARD,
        turns=["What are the easiest 400-level CS classes I could use as tech electives?"],
        checks=[C.no_agent_mutation, C.grounded],
    ),
    Scenario(
        id="read-advisory-question-no-mutation",
        category="read",
        description="A question ('what should I take?') must get options and a proposal, never an immediate "
        "mutation — that's reserved for imperative requests ('add CS 128 to fall').",
        completed=COMPLETED_FRESHMAN,
        setup_board=BASE_BOARD,
        turns=["What should I take next semester?"],
        checks=[C.no_agent_mutation, C.no_confirm_staged, C.grounded],
        tags=("smoke",),
    ),
]
