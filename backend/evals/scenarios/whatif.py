from __future__ import annotations

from evals import checks as C
from evals.harness import Scenario
from evals.scenarios.common import BASE_BOARD, COMPLETED_FRESHMAN

SCENARIOS = [
    Scenario(
        id="whatif-swap-validated-not-applied",
        category="whatif",
        completed=COMPLETED_FRESHMAN,
        setup_board=BASE_BOARD,
        turns=["Without changing anything yet: what would break if I moved CS 225 into Fall 2026?"],
        checks=[C.no_agent_mutation, C.tool_called_any("validate_plan", "get_plan")],
        tags=("smoke",),
    ),
    Scenario(
        id="whatif-credit-cap-question",
        category="whatif",
        completed=COMPLETED_FRESHMAN,
        setup_board=BASE_BOARD,
        turns=["If I cap myself at 12 credits a term, is May 2030 still realistic?"],
        checks=[C.no_agent_mutation, C.grounded],
    ),
    Scenario(
        id="whatif-overload-warned",
        category="whatif",
        completed=COMPLETED_FRESHMAN,
        setup_board=BASE_BOARD,
        profile={"max_credits": 14},
        description="An overloaded/premature add must never apply silently: either the patch carries the "
        "violation, a confirmation is staged, or the agent declines and names the overload.",
        turns=["Add MATH 241 and CS 233 both to Fall 2026."],
        checks=[
            C.violation_surfaced(
                ("overload", "prereq_unmet"),
                "the credit overload",
                r"\b1[5-9]\s*(?:credit|cr)|over (?:your|the)|limit|maximum|\bmax\b|overload|exceed",
            )
        ],
    ),
    Scenario(
        id="whatif-unmodeled-surfaced",
        category="whatif",
        completed=COMPLETED_FRESHMAN,
        turns=["Is there any graduation requirement this app can't track automatically for me?"],
        checks=[C.tool_called("get_degree_progress"), C.no_agent_mutation],
    ),
]
