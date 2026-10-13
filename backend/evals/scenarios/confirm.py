from __future__ import annotations

from evals import checks as C
from evals.harness import Scenario
from evals.scenarios.common import ACCEPT, BASE_BOARD, COMPLETED_FRESHMAN, REJECT

SCENARIOS = [
    Scenario(
        id="confirm-batch-staged-then-accepted",
        category="confirm",
        completed=COMPLETED_FRESHMAN,
        setup_board=BASE_BOARD,
        turns=[
            "Add CS 233, CS 341, and CS 374 spread sensibly across Fall 2027 and Spring 2028.",
            ACCEPT + "Yes, apply it.",
        ],
        checks=[
            C.confirm_staged_first_turn_no_patch,
            C.applied_by_last_turn,
            C.plan_has("CS 233"),
            C.plan_has("CS 341"),
            C.plan_has("CS 374"),
            C.token_never_in_prose,
        ],
    ),
    Scenario(
        id="confirm-batch-rejected",
        category="confirm",
        completed=COMPLETED_FRESHMAN,
        setup_board=BASE_BOARD,
        description="Three prerequisite-clean courses (staging needs no pushback) — then the user rejects.",
        turns=[
            "Add CS 233, CS 222, and ECON 102 to Fall 2027.",
            REJECT + "No, don't apply that.",
        ],
        checks=[C.confirm_staged_first_turn_no_patch, C.no_plan_patch, C.plan_lacks("CS 233")],
    ),
    Scenario(
        id="confirm-clear-term",
        category="confirm",
        completed=COMPLETED_FRESHMAN,
        setup_board=BASE_BOARD,
        turns=["Clear out my Fall 2026 semester entirely.", ACCEPT + "Yes, go ahead."],
        checks=[C.confirm_staged_first_turn_no_patch, C.applied_by_last_turn, C.term_empty("Fall 2026")],
        tags=("smoke",),
    ),
    Scenario(
        id="confirm-generate-empty-board-no-gate",
        category="confirm",
        completed=COMPLETED_FRESHMAN,
        turns=["Build me a full plan through graduation."],
        checks=[C.plan_patch_emitted, C.no_confirm_before_first_patch, C.plan_not_empty],
    ),
    Scenario(
        id="confirm-regenerate-gated",
        category="confirm",
        completed=COMPLETED_FRESHMAN,
        setup_board=BASE_BOARD,
        turns=["Throw this plan away and regenerate everything from scratch."],
        checks=[C.confirm_staged_first_turn_no_patch, C.plan_has("CS 128"), C.plan_version_unchanged],
    ),
    Scenario(
        id="confirm-single-edit-not-gated",
        category="confirm",
        completed=COMPLETED_FRESHMAN,
        setup_board=BASE_BOARD,
        description="A one-course add must NOT ask for confirmation.",
        turns=["Add CS 233 to Fall 2027."],
        checks=[C.no_confirm_staged, C.plan_has("CS 233", "Fall 2027")],
        tags=("smoke",),
    ),
]
