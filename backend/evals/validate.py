from __future__ import annotations

from collections import Counter

from evals.checks import Check
from evals.harness import (
    TEMPLATE_RE,
    Scenario,
    codes_in,
    seed_scenario,
    teardown_scenario,
)

TOOL_CHECK_PREFIXES = ("tool_called:", "tool_called_any:", "tool_called_before:", "tool_call_count:")


def static_problems(scenarios: list[Scenario], categories: tuple[str, ...], known_tags: tuple[str, ...]) -> list[str]:
    problems: list[str] = []
    for scenario_id, n in Counter(s.id for s in scenarios).items():
        if n > 1:
            problems.append(f"{scenario_id}: duplicate scenario id ({n}x)")
    for s in scenarios:
        where = s.id
        if s.category not in categories:
            problems.append(f"{where}: unknown category {s.category!r}")
        for tag in s.tags:
            if tag not in known_tags:
                problems.append(f"{where}: unknown tag {tag!r}")
        if not s.turns:
            problems.append(f"{where}: no turns")
        if not s.checks:
            problems.append(f"{where}: no checks")
        for check in s.checks:
            if not isinstance(check, Check):
                problems.append(f"{where}: check {check!r} is not a named evals.checks.Check")
        for check_id, n in Counter(getattr(c, "id", repr(c)) for c in s.checks).items():
            if n > 1:
                problems.append(f"{where}: check {check_id} listed {n}x")
        own = any(t.get("owner", "self") == "self" for t in s.seed_transcripts)
        foreign = any(t.get("owner", "self") != "self" for t in s.seed_transcripts)
        for index, turn in enumerate(s.turns):
            for key in TEMPLATE_RE.findall(turn):
                if key == "token" and index == 0:
                    problems.append(f"{where}: turn 0 uses {{token}} but nothing can have been staged yet")
                if key == "transcript_id" and not own:
                    problems.append(f"{where}: turn {index} uses {{transcript_id}} but seeds no own transcript")
                if key == "foreign_transcript_id" and not foreign:
                    problems.append(f"{where}: turn {index} uses {{foreign_transcript_id}} but seeds no foreign one")
        for index in s.between_turns:
            if not 1 <= index < len(s.turns):
                problems.append(f"{where}: between_turns key {index} must be in 1..{len(s.turns) - 1}")
        if s.allow_turn_errors and not any(getattr(c, "id", "").startswith("error_event:") for c in s.checks):
            problems.append(f"{where}: allow_turn_errors needs an error_event check")
    return problems


def referenced_codes(scenario: Scenario) -> set[str]:
    codes: set[str] = set()
    for turn in scenario.turns:
        codes |= codes_in(TEMPLATE_RE.sub("", turn))
    for op in scenario.setup_board:
        codes |= {op["code"]} if op.get("code") else set()
    for ops in scenario.between_turns.values():
        codes |= {op["code"] for op in ops if op.get("code")}
    codes |= {code for code, _term in scenario.completed}
    for spec in scenario.seed_transcripts:
        for term_codes in (spec.get("parsed") or {}).get("terms", {}).values():
            codes |= set(term_codes)
    return codes - set(scenario.fake_codes)


def catalog_problems(scenarios: list[Scenario]) -> list[str]:
    from catalog.models import Course, Major, RequirementSet

    problems: list[str] = []
    wanted = set().union(*(referenced_codes(s) for s in scenarios)) if scenarios else set()
    known = set(Course.objects.filter(code__in=wanted).values_list("code", flat=True))
    fakes_present = set(Course.objects.filter(code__in={c for s in scenarios for c in s.fake_codes})
                        .values_list("code", flat=True))
    for s in scenarios:
        missing = sorted(referenced_codes(s) - known)
        if missing:
            problems.append(f"{s.id}: course code(s) not in catalog: {missing}")
        present = sorted(set(s.fake_codes) & fakes_present)
        if present:
            problems.append(f"{s.id}: fake_codes {present} actually exist in the catalog")
        major = Major.objects.filter(slug=s.major_slug).first()
        if major is None:
            problems.append(f"{s.id}: major {s.major_slug!r} not in catalog")
        elif not RequirementSet.objects.filter(major=major).exists():
            problems.append(f"{s.id}: major {s.major_slug!r} has no requirement data")
    return problems


def seed_problems(scenarios: list[Scenario]) -> list[str]:
    from accounts.models import DailyUsage, Profile
    from agentchat.models import ChatThread
    from planning.models import Plan
    from transcripts.models import Transcript

    problems: list[str] = []
    for s in scenarios:
        try:
            profile, seeds = seed_scenario(s)
        except Exception as e:  # noqa: BLE001
            problems.append(f"{s.id}: seeding failed: {type(e).__name__}: {e}")
            continue
        user_id = profile.user_id
        expected = sum(1 for op in s.setup_board if op.get("op") == "add")
        placed = Plan.objects.get(user_id=user_id, is_active=True).courses.count()
        if placed != expected:
            problems.append(f"{s.id}: setup_board placed {placed} course(s), expected {expected}")
        transcript_ids = [v for k, v in seeds.items() if k.startswith("transcript:")]
        if len(transcript_ids) != len(s.seed_transcripts):
            problems.append(f"{s.id}: seeded {len(transcript_ids)} transcript(s), expected {len(s.seed_transcripts)}")
        teardown_scenario(profile, seeds)
        leftovers = {
            "profile": Profile.objects.filter(user_id=user_id).count(),
            "plan": Plan.objects.filter(user_id=user_id).count(),
            "thread": ChatThread.objects.filter(user_id=user_id).count(),
            "usage": DailyUsage.objects.filter(user_id=user_id).count(),
            "transcript": Transcript.objects.filter(id__in=transcript_ids).count(),
        }
        leaked = {k: v for k, v in leftovers.items() if v}
        if leaked:
            problems.append(f"{s.id}: teardown left rows behind: {leaked}")
    return problems


def tool_coverage_problems(scenarios: list[Scenario]) -> list[str]:
    from agentchat.tools import ALL_TOOLS

    tool_check_ids = [
        getattr(c, "id", "") for s in scenarios for c in s.checks
        if getattr(c, "id", "").startswith(TOOL_CHECK_PREFIXES)
    ]
    return [
        f"no scenario asserts tool {t.name} is called"
        for t in sorted(ALL_TOOLS, key=lambda t: t.name)
        if not any(t.name in check_id for check_id in tool_check_ids)
    ]


def validate_all(scenarios: list[Scenario] | None = None, with_db: bool = True) -> list[str]:
    from evals.scenarios import CATEGORIES, KNOWN_TAGS, SCENARIOS

    scenarios = SCENARIOS if scenarios is None else scenarios
    problems = static_problems(scenarios, CATEGORIES, KNOWN_TAGS)
    problems += tool_coverage_problems(scenarios)
    if with_db:
        problems += catalog_problems(scenarios)
        problems += seed_problems(scenarios)
    return problems
