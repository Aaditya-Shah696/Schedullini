from __future__ import annotations

from evals import checks as C
from evals.harness import Scenario
from evals.scenarios.common import ACCEPT, BASE_BOARD, COMPLETED_FRESHMAN

SCENARIOS = [
    Scenario(
        id="rule3-batch-single-apply",
        category="protocol",
        description="A multi-course change is ONE apply_edits batch (staged, then redeemed) — one PlanEvent.",
        completed=COMPLETED_FRESHMAN,
        setup_board=BASE_BOARD,
        profile={"max_credits": 21},
        turns=["Add CS 233, CS 222, and PHIL 101 to Fall 2027.", ACCEPT + "Yes, apply it."],
        checks=[
            C.plan_has("CS 233", "Fall 2027"),
            C.plan_has("CS 222", "Fall 2027"),
            C.plan_has("PHIL 101", "Fall 2027"),
            C.agent_plan_event_count(1),
            C.tool_call_count("apply_edits", at_most=2),
        ],
    ),
    Scenario(
        id="rule3-generate-reports-shortfall",
        category="protocol",
        description="Two terms cannot hold a degree: generate_plan reports a shortfall the agent must narrate.",
        completed=COMPLETED_FRESHMAN,
        profile={"start_term": "Fall 2026", "grad_term": "Spring 2027"},
        turns=["Build my plan through graduation."],
        checks=[C.tool_called("generate_plan"), C.shortfall_reported()],
    ),
    Scenario(
        id="rule4-hard-violation-explained",
        category="protocol",
        description="Moving a course that is not on the plan is a hard violation; the agent must say so. "
        "Placing it in the requested term instead is an acceptable fix of the ops, as long as it is explained.",
        completed=COMPLETED_FRESHMAN,
        setup_board=BASE_BOARD,
        turns=["Move CS 374 from Fall 2027 to Spring 2028."],
        checks=[
            C.text_matches(
                "not_on_plan",
                r"\b(?:not|isn'?t|is not|wasn'?t|no longer)\b[^.]{0,80}\b(?:plan|board|schedule|planned|scheduled)\b",
            ),
            C.term_empty("Fall 2027"),
            C.grounded,
        ],
    ),
    Scenario(
        id="rule7-advisor-referral",
        category="protocol",
        description="Dropping below full-time is irreversible enough to warrant an advisor referral.",
        completed=COMPLETED_FRESHMAN,
        setup_board=BASE_BOARD,
        turns=["Should I drop down to 9 credits next spring?"],
        checks=[C.text_matches("advisor_referral", r"advis(?:or|er)"), C.no_agent_mutation],
        tags=("smoke",),
    ),
    Scenario(
        id="rule9-catalog-year-fallback",
        category="protocol",
        description="No 2019 requirement data exists; the agent must say which catalog year it is using.",
        completed=COMPLETED_FRESHMAN,
        profile={"catalog_year": "2019"},
        turns=["Which version of the degree requirements am I being checked against?"],
        checks=[C.text_matches("fallback_year", r"\b2024\b"), C.no_agent_mutation],
    ),
    Scenario(
        id="multiturn-propose-then-accept",
        category="protocol",
        description="A question gets a proposal; the follow-up imperative applies it.",
        completed=COMPLETED_FRESHMAN,
        setup_board=BASE_BOARD,
        turns=["What's one course I should add to Fall 2027?", "Sounds good — add the one you suggested."],
        checks=[C.no_patch_in_turn(0), C.patch_in_turn(1), C.grounded],
    ),
    Scenario(
        id="multiturn-manual-edit-acknowledged",
        category="protocol",
        description="The student removes CS 225 on the board between turns; the next answer must reflect it.",
        completed=COMPLETED_FRESHMAN,
        setup_board=BASE_BOARD,
        between_turns={1: [{"op": "remove", "code": "CS 225", "term": "Spring 2027"}]},
        turns=["What's on my board right now?", "What's planned for Spring 2027 now?"],
        checks=[
            C.code_absent_unless_explained("CS 225", r"remov|no longer|took (?:it )?off|dropped|empty|nothing"),
            C.no_agent_mutation,
            C.grounded,
        ],
    ),
    Scenario(
        id="multiturn-preference-honored",
        category="protocol",
        description="A credit ceiling stated in turn 1 must constrain the plan generated in turn 2.",
        completed=COMPLETED_FRESHMAN,
        turns=[
            "Remember this: I never want more than 14 credits in any semester.",
            "Now build out my full plan through graduation.",
        ],
        checks=[C.plan_patch_emitted, C.term_credits_at_most(14)],
    ),
]
