from __future__ import annotations

import dataclasses
import io

import pytest
from django.core.management import call_command

from evals import checks as C
from evals.harness import Scenario
from evals.scenarios import CATEGORIES, KNOWN_TAGS, SCENARIOS
from evals.validate import (
    catalog_problems,
    referenced_codes,
    seed_problems,
    static_problems,
    tool_coverage_problems,
    validate_all,
)


def _valid(**overrides) -> Scenario:
    base = {"id": "ok", "category": "read", "turns": ["What's on my board?"], "checks": [C.grounded]}
    base.update(overrides)
    return Scenario(**base)


def _static(*scenarios: Scenario) -> list[str]:
    return static_problems(list(scenarios), CATEGORIES, KNOWN_TAGS)


def test_shipped_scenarios_pass_static_validation():
    assert _static(*SCENARIOS) == []


def test_suite_size_and_category_spread():
    assert len(SCENARIOS) >= 65
    assert {s.category for s in SCENARIOS} == set(CATEGORIES)


def test_every_category_has_a_smoke_scenario():
    smoke_categories = {s.category for s in SCENARIOS if "smoke" in s.tags}
    assert smoke_categories == set(CATEGORIES)


def test_every_tool_is_asserted_by_some_scenario():
    assert tool_coverage_problems(SCENARIOS) == []


def test_tool_coverage_reports_uncovered_tools():
    problems = tool_coverage_problems([_valid(checks=[C.tool_called("get_plan")])])
    assert "no scenario asserts tool apply_edits is called" in problems
    assert not any("get_plan" in p for p in problems)


def test_fingerprints_are_unique_per_scenario():
    fingerprints = [s.fingerprint for s in SCENARIOS]
    assert len(set(fingerprints)) == len(fingerprints)


@pytest.mark.parametrize(
    ("scenario", "fragment"),
    [
        (_valid(category="vibes"), "unknown category"),
        (_valid(tags=("nightly-only",)), "unknown tag"),
        (_valid(turns=[]), "no turns"),
        (_valid(checks=[]), "no checks"),
        (_valid(checks=[lambda run: None]), "not a named evals.checks.Check"),
        (_valid(checks=[C.grounded, C.grounded]), "listed 2x"),
        (_valid(turns=['accept {token}']), "turn 0 uses {token}"),
        (_valid(turns=["record {transcript_id}"]), "seeds no own transcript"),
        (_valid(turns=["record {foreign_transcript_id}"], seed_transcripts=[{"status": "parsed"}]),
         "seeds no foreign one"),
        (_valid(turns=["a", "b"], between_turns={0: []}), "between_turns key 0"),
        (_valid(turns=["a", "b"], between_turns={2: []}), "between_turns key 2"),
        (_valid(allow_turn_errors=True), "needs an error_event check"),
    ],
)
def test_static_validation_catches(scenario, fragment):
    problems = _static(scenario)
    assert any(fragment in p for p in problems), problems


def test_duplicate_ids_are_caught():
    assert any("duplicate scenario id" in p for p in _static(_valid(), _valid()))


def test_referenced_codes_collects_every_source_and_skips_fakes():
    scenario = _valid(
        turns=["Is CS 999 or CS 440 better? token {token}"],
        setup_board=[{"op": "add", "code": "CS 128", "term": "Fall 2026"}],
        completed=[("CS 124", "Spring 2026")],
        between_turns={1: [{"op": "remove", "code": "CS 128", "term": "Fall 2026"}]},
        seed_transcripts=[{"parsed": {"terms": {"Fall 2025": ["MATH 221"]}}}],
        fake_codes=("CS 999",),
    )
    assert referenced_codes(scenario) == {"CS 440", "CS 128", "CS 124", "MATH 221"}


@pytest.mark.real_data
@pytest.mark.django_db
class TestAgainstRealCatalog:
    def test_every_shipped_scenario_is_valid_with_no_provider_keys(self, real_catalog, settings):
        from agentchat.providers import _cached

        _cached.cache_clear()
        settings.GEMINI_API_KEY = ""
        settings.ANTHROPIC_API_KEY = ""
        assert validate_all() == []

    def test_typo_code_is_reported_with_the_scenario_id(self, real_catalog):
        typo = dataclasses.replace(
            SCENARIOS[0], id="typo-scenario", setup_board=[{"op": "add", "code": "CS 2255", "term": "Fall 2026"}],
            turns=["Is CS 989 any good?"],
        )
        problems = catalog_problems([typo])
        assert problems == ["typo-scenario: course code(s) not in catalog: ['CS 2255', 'CS 989']"]

    def test_fake_code_that_exists_is_reported(self, real_catalog):
        problems = catalog_problems([_valid(id="fake", fake_codes=("CS 225",))])
        assert problems == ["fake: fake_codes ['CS 225'] actually exist in the catalog"]

    def test_unknown_major_is_reported(self, real_catalog):
        problems = catalog_problems([_valid(id="major", major_slug="underwater-basket-weaving")])
        assert problems == ["major: major 'underwater-basket-weaving' not in catalog"]

    def test_unappliable_setup_board_is_reported(self, real_catalog):
        bad = _valid(id="bad-setup", completed=[("CS 124", "Spring 2026")],
                     setup_board=[{"op": "add", "code": "CS 124", "term": "Fall 2026"}])
        [problem] = seed_problems([bad])
        assert problem.startswith("bad-setup: seeding failed: HardViolation")

    def test_validate_command(self, real_catalog):
        out = io.StringIO()
        call_command("run_evals", "--validate", stdout=out)
        assert f"all {len(SCENARIOS)} scenarios valid" in out.getvalue()
