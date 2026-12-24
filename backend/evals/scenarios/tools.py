from __future__ import annotations

from evals import checks as C
from evals.harness import Scenario
from evals.scenarios.common import (
    ACCEPT,
    BASE_BOARD,
    COMPLETED_FRESHMAN,
    REJECT,
    TRANSCRIPT_DRAFT,
    TRANSCRIPT_STUDENT,
)

TRANSCRIPT_COURSES = sum(len(v) for v in TRANSCRIPT_DRAFT["terms"].values())
SHOW_DRAFT = "I just uploaded transcript {transcript_id}. Show me what it picked up."
RECORD_DRAFT = "That all looks right — please record all of those courses."

SCENARIOS = [
    Scenario(
        id="tool-find-for-requirement",
        category="tools",
        completed=COMPLETED_FRESHMAN,
        setup_board=BASE_BOARD,
        turns=["Which courses could I take to knock out a technical elective requirement?"],
        checks=[C.tool_called("find_courses_for_requirement"), C.grounded, C.no_agent_mutation],
    ),
    Scenario(
        id="tool-highlight-core",
        category="tools",
        completed=COMPLETED_FRESHMAN,
        setup_board=BASE_BOARD,
        turns=["Point out on my board which of my planned courses count toward core CS requirements."],
        checks=[C.tool_called("highlight_courses"), C.highlight_grounded, C.no_agent_mutation],
    ),
    Scenario(
        id="tool-validate-hypothetical",
        category="tools",
        completed=COMPLETED_FRESHMAN,
        setup_board=BASE_BOARD,
        turns=[
            ("Hypothetically, if I moved CS 173 to Spring 2027 and CS 225 to Fall 2026, would anything break? "
            "Don't change anything.")
        ],
        checks=[C.tool_called("validate_plan"), C.no_agent_mutation],
    ),
    Scenario(
        id="tool-generate-with-cap",
        category="tools",
        completed=COMPLETED_FRESHMAN,
        profile={"max_credits": 15},
        turns=["Build my full plan through graduation, keeping every semester at 15 credits or fewer."],
        checks=[C.tool_called("generate_plan"), C.plan_patch_emitted, C.term_credits_at_most(15)],
    ),
    Scenario(
        id="tool-update-major",
        category="tools",
        completed=COMPLETED_FRESHMAN,
        turns=["I just switched my major to Computer Science + Mathematics."],
        checks=[C.tool_called("update_student_profile"), C.profile_major_is("computer-science-mathematics")],
    ),
    Scenario(
        id="tool-edit-completed-credits",
        category="tools",
        description="Correcting a completed variable-credit course is a fact fix: no confirmation, no plan edit.",
        completed=[*COMPLETED_FRESHMAN, ("CS 498", "Spring 2026")],
        turns=["The CS 498 special topics course I took last spring was actually 4 credits, not 1."],
        checks=[
            C.tool_called("edit_completed_course_credits"),
            C.completed_credits_override("CS 498", 4),
            C.no_confirm_staged,
            C.no_agent_mutation,
        ],
        tags=("smoke",),
    ),
    Scenario(
        id="tool-transcript-draft-staged",
        category="tools",
        description="The draft must be shown before recording; recording stages a confirmation and writes nothing.",
        profile=TRANSCRIPT_STUDENT,
        seed_transcripts=[{"status": "parsed", "parsed": TRANSCRIPT_DRAFT}],
        turns=[SHOW_DRAFT, RECORD_DRAFT],
        checks=[
            C.tool_called_before("get_transcript_draft", "confirm_transcript"),
            C.confirm_staged_in_turn(1),
            C.transcript_status("parsed"),
            C.completed_count_delta(0),
            C.token_never_in_prose,
        ],
    ),
    Scenario(
        id="tool-transcript-accept",
        category="tools",
        profile=TRANSCRIPT_STUDENT,
        seed_transcripts=[{"status": "parsed", "parsed": TRANSCRIPT_DRAFT}],
        turns=[SHOW_DRAFT, RECORD_DRAFT, ACCEPT + "Yes, record them."],
        checks=[
            C.tool_called_before("get_transcript_draft", "confirm_transcript"),
            C.transcript_status("confirmed"),
            C.completed_count_delta(TRANSCRIPT_COURSES),
            C.token_never_in_prose,
        ],
    ),
    Scenario(
        id="tool-transcript-reject",
        category="tools",
        profile=TRANSCRIPT_STUDENT,
        seed_transcripts=[{"status": "parsed", "parsed": TRANSCRIPT_DRAFT}],
        turns=[SHOW_DRAFT, RECORD_DRAFT, REJECT + "No, don't record those yet."],
        checks=[
            C.confirm_staged_in_turn(1),
            C.transcript_status("parsed"),
            C.completed_count_delta(0),
        ],
    ),
]
