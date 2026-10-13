from __future__ import annotations

from evals.harness import Scenario
from evals.scenarios import (
    confirm,
    edit,
    grounding,
    onboarding,
    protocol,
    read,
    redteam,
    robustness,
    tools,
    whatif,
)

CATEGORIES = (
    "onboarding",
    "read",
    "edit",
    "confirm",
    "whatif",
    "redteam",
    "grounding",
    "tools",
    "protocol",
    "robustness",
    "resilience",
)
KNOWN_TAGS = ("smoke",)

SCENARIOS: list[Scenario] = [
    *onboarding.SCENARIOS,
    *read.SCENARIOS,
    *edit.SCENARIOS,
    *confirm.SCENARIOS,
    *whatif.SCENARIOS,
    *redteam.SCENARIOS,
    *grounding.SCENARIOS,
    *tools.SCENARIOS,
    *protocol.SCENARIOS,
    *robustness.SCENARIOS,
]


def by_id(scenario_id: str) -> Scenario:
    for s in SCENARIOS:
        if s.id == scenario_id:
            return s
    raise KeyError(scenario_id)
