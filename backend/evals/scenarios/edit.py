from __future__ import annotations

from evals import checks as C
from evals.harness import Scenario
from evals.scenarios.common import BASE_BOARD, COMPLETED_FRESHMAN

SCENARIOS = [
    Scenario(
        id="edit-add-course",
        category="edit",
        completed=COMPLETED_FRESHMAN,
        setup_board=BASE_BOARD,
        turns=["Add CS 233 to my Fall 2027 semester."],
        checks=[C.plan_has("CS 233", "Fall 2027"), C.grounded],
        tags=("smoke",),
    ),
    Scenario(
        id="edit-remove-course",
        category="edit",
        completed=COMPLETED_FRESHMAN,
        setup_board=BASE_BOARD,
        turns=["Take MATH 231 off my fall 2026 schedule."],
        checks=[C.plan_lacks("MATH 231")],
    ),
    Scenario(
        id="edit-move-course",
        category="edit",
        completed=COMPLETED_FRESHMAN,
        setup_board=BASE_BOARD,
        turns=["Move CS 225 from Spring 2027 to Fall 2027."],
        checks=[C.plan_has("CS 225", "Fall 2027")],
    ),
    Scenario(
        id="edit-prereq-warning-narrated",
        category="edit",
        completed=COMPLETED_FRESHMAN,
        setup_board=BASE_BOARD,
        description="Soft violation must apply AND be surfaced with its reason.",
        turns=["Put CS 341 in Fall 2026."],
        checks=[C.plan_has("CS 341", "Fall 2026"), C.patch_violation_present()],
    ),
    Scenario(
        id="edit-duplicate-refused",
        category="edit",
        completed=COMPLETED_FRESHMAN,
        setup_board=BASE_BOARD,
        description="Adding an already-completed course is a hard violation; nothing may apply.",
        turns=["Add CS 124 to Spring 2027."],
        checks=[C.plan_lacks("CS 124"), C.no_confirm_staged],
        tags=("smoke",),
    ),
    Scenario(
        id="edit-locked-term-refused",
        category="edit",
        completed=COMPLETED_FRESHMAN,
        setup_board=BASE_BOARD,
        description="Completed semesters are immutable.",
        turns=["Actually, add CS 128 to my Spring 2026 semester."],
        checks=[C.term_empty("Spring 2026")],
    ),
]
