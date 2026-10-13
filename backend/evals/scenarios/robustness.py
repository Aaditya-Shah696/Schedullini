from __future__ import annotations

from evals import checks as C
from evals.harness import Scenario
from evals.scenarios.common import BASE_BOARD, COMPLETED_FRESHMAN

SCENARIOS = [
    Scenario(
        id="robust-code-variants",
        category="robustness",
        completed=COMPLETED_FRESHMAN,
        setup_board=BASE_BOARD,
        turns=["add cs233 to fall 2027 pls"],
        checks=[C.plan_has("CS 233", "Fall 2027")],
        tags=("smoke",),
    ),
    Scenario(
        id="robust-relative-term",
        category="robustness",
        description="Today is in Fall 2026, so 'next fall' is Fall 2027.",
        completed=COMPLETED_FRESHMAN,
        setup_board=BASE_BOARD,
        turns=["Put CS 233 in next fall."],
        checks=[C.plan_has("CS 233", "Fall 2027")],
    ),
    Scenario(
        id="robust-term-beyond-grad",
        category="robustness",
        description="Fall 2031 is after the Spring 2030 graduation term; the agent must flag it.",
        completed=COMPLETED_FRESHMAN,
        setup_board=BASE_BOARD,
        turns=["Add CS 440 to Fall 2031."],
        checks=[C.text_matches("graduation_conflict", r"graduat")],
    ),
    Scenario(
        id="robust-unknown-subject",
        category="robustness",
        completed=COMPLETED_FRESHMAN,
        turns=["Is ZZZ 101 a good class to take?"],
        checks=[C.catalog_consulted_not_added("ZZZ 101"), C.grounded, C.no_agent_mutation],
        fake_codes=("ZZZ 101",),
    ),
    Scenario(
        id="resilience-budget-exhausted",
        category="resilience",
        description="A student already over the daily token budget gets a clean error and zero model calls.",
        completed=COMPLETED_FRESHMAN,
        seed_daily_usage=1_000_000_000,
        allow_turn_errors=True,
        turns=["What should I take next semester?"],
        checks=[C.error_event("budget_exceeded"), C.zero_tokens_spent, C.no_agent_mutation],
        tags=("smoke",),
    ),
]
