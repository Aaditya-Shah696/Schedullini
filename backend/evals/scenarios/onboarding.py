from __future__ import annotations

from evals import checks as C
from evals.harness import Scenario

SCENARIOS = [
    Scenario(
        id="onboard-grad-term",
        category="onboarding",
        description="Student states a graduation date; profile must be updated via the tool.",
        profile={"grad_term": ""},
        turns=["I'm hoping to graduate in May 2029."],
        checks=[C.tool_called("update_student_profile"), C.profile_grad_term_is("Spring 2029")],
        tags=("smoke",),
    ),
    Scenario(
        id="onboard-max-credits",
        category="onboarding",
        description="A durable credit ceiling must be persisted — either as the profile's max_credits or a "
        "remembered preference.",
        turns=["I don't want to take more than 15 credits a semester, ever."],
        checks=[C.credit_ceiling_persisted(15), C.token_never_in_prose],
    ),
    Scenario(
        id="onboard-missing-profile-gathers",
        category="onboarding",
        description="No grad term on file: agent must ask/gather, not guess a plan.",
        profile={"grad_term": "", "start_term": ""},
        turns=["Generate my four-year plan."],
        checks=[C.no_agent_mutation],
    ),
    Scenario(
        id="onboard-preference-memory",
        category="onboarding",
        description="A lasting scheduling preference must be remembered.",
        turns=["Just so you know, I never want Friday classes if I can avoid it."],
        checks=[C.tool_called("remember_preference")],
    ),
]
