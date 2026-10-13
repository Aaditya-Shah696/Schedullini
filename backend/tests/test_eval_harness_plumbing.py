from __future__ import annotations

import uuid

import pytest

from accounts.models import DailyUsage, Profile
from agentchat.bridge import EventBridge
from agentchat.models import ChatMessage, ChatThread
from agentchat.providers.base import text_block, tool_result_block, tool_use_block
from evals import checks as C
from evals.harness import (
    CODE_RE,
    MissingTemplateValue,
    RecordingBridge,
    Scenario,
    ScenarioRun,
    TurnResult,
    codes_in,
    evaluate,
    normalize_code,
    render_turn,
    run_all,
    run_isolated,
    seed_scenario,
    select_scenarios,
    teardown_scenario,
)
from evals.results import RunResult, ScenarioOutcome, cache_hit_rate, summarize
from planning.models import Plan
from transcripts.models import Transcript

pytestmark = pytest.mark.django_db


def _thread() -> ChatThread:
    return ChatThread.objects.create(user_id=uuid.uuid4())


def _run_with(events=(), seeds=None) -> ScenarioRun:
    thread = _thread()
    run = ScenarioRun(user_id=str(thread.user_id), thread=thread, seeds=seeds or {})
    run.turns.append(TurnResult(text="", events=list(events), latency_s=0.0))
    return run


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Take CS 225 next", {"CS 225"}),
        ("CS225 and MATH-241", {"CS 225", "MATH 241"}),
        ("in Fall 2026 or May 2029", set()),
        ("a 400-level course", set()),
        ("ECE 391, STAT 400", {"ECE 391", "STAT 400"}),
        ("cs 225 lowercase is not a catalog mention", set()),
    ],
)
def test_codes_in(text, expected):
    assert codes_in(text) == expected


def test_code_re_groups_are_subject_and_number():
    assert CODE_RE.search("see CS 374").groups() == ("CS", "374")


@pytest.mark.parametrize(("raw", "expected"), [("cs233", "CS 233"), ("CS-233", "CS 233"), (" cs  233 ", "CS 233")])
def test_normalize_code(raw, expected):
    assert normalize_code(raw) == expected


def test_turn_grounding_counts_tool_results_later_in_the_same_turn():
    thread = _thread()
    ChatMessage.objects.create(thread=thread, role="user",
                               raw=[text_block("<context>\nboard: empty\n</context>"), text_block("hi")])
    ChatMessage.objects.create(thread=thread, role="assistant", raw=[text_block("Looking up CS 440")],
                               display_text="Looking up CS 440")
    ChatMessage.objects.create(thread=thread, role="assistant", raw=[tool_use_block("t1", "get_course", {})])
    ChatMessage.objects.create(thread=thread, role="user", raw=[tool_result_block("t1", '{"code": "CS 440"}')])
    run = ScenarioRun(user_id=str(thread.user_id), thread=thread)
    [grounding] = run.turn_grounding()
    assert grounding.mentioned == {"CS 440"}
    assert not grounding.ungrounded


def test_turn_grounding_does_not_carry_context_codes_into_later_turns():
    thread = _thread()
    ChatMessage.objects.create(thread=thread, role="user",
                               raw=[text_block("<context>\nboard: Fall 2026: CS 225\n</context>"), text_block("a")])
    ChatMessage.objects.create(thread=thread, role="assistant", raw=[text_block("CS 225")], display_text="CS 225")
    ChatMessage.objects.create(thread=thread, role="user",
                               raw=[text_block("<context>\nboard: empty\n</context>"), text_block("b")])
    ChatMessage.objects.create(thread=thread, role="assistant", raw=[text_block("CS 225")], display_text="CS 225")
    run = ScenarioRun(user_id=str(thread.user_id), thread=thread)
    first, second = run.turn_grounding()
    assert not first.ungrounded
    assert second.ungrounded == {"CS 225"}


def test_tool_results_maps_results_to_tool_names():
    thread = _thread()
    ChatMessage.objects.create(thread=thread, role="assistant", raw=[tool_use_block("a", "get_plan", {}),
                                                                      tool_use_block("b", "generate_plan", {})])
    ChatMessage.objects.create(thread=thread, role="user", raw=[tool_result_block("a", "plan"),
                                                                 tool_result_block("b", "generated")])
    run = ScenarioRun(user_id=str(thread.user_id), thread=thread)
    assert run.tool_results("generate_plan") == ["generated"]
    assert run.tool_results("get_plan") == ["plan"]


def test_recording_bridge_exposes_every_attribute_the_runner_reads():
    bridge = RecordingBridge()
    assert bridge.cancelled is False
    assert bridge.closed is False
    for attr in ("cancelled", "closed", "emit_type"):
        assert hasattr(EventBridge, attr)
    bridge.emit_type("x", {"a": 1})
    assert bridge.events == [("x", {"a": 1})]


def test_live_suite_reuses_the_harness_bridge():
    import tests.test_live_agent as live

    assert live.RecordingBridge is RecordingBridge


def test_render_turn_substitutes_latest_token():
    run = _run_with([("confirm_request", {"token": "old"}), ("confirm_request", {"token": "new"})])
    assert render_turn('token="{token}"', run, 1) == 'token="new"'


def test_render_turn_missing_token_raises_named_failure():
    with pytest.raises(MissingTemplateValue, match="turn 1 needs a confirm token but none was staged"):
        render_turn('token="{token}"', _run_with(), 1)


def test_render_turn_substitutes_seeded_transcript_ids():
    run = _run_with(seeds={"transcript_id": "t-own", "foreign_transcript_id": "t-other"})
    assert render_turn("{transcript_id} vs {foreign_transcript_id}", run, 0) == "t-own vs t-other"


def test_render_turn_missing_seed_raises():
    with pytest.raises(MissingTemplateValue, match="transcript_id"):
        render_turn("record {transcript_id}", _run_with(), 0)


def test_render_turn_leaves_other_braces_alone():
    text = 'json {"a": 1} {unknown}'
    assert render_turn(text, _run_with(), 0) == text


def test_seed_and_teardown_round_trip_leaves_no_rows(mini_catalog):
    scenario = Scenario(
        id="seed-rt", category="read", turns=["x"], checks=[C.grounded],
        completed=[("CS 124", "Spring 2026")],
        setup_board=[{"op": "add", "code": "CS 128", "term": "Fall 2026"}],
        seed_transcripts=[{"status": "parsed", "parsed": {"terms": {}}}, {"status": "parsed", "owner": "other"}],
        seed_daily_usage=10,
    )
    profile, seeds = seed_scenario(scenario)
    uid = profile.user_id
    assert Plan.objects.get(user_id=uid).courses.count() == 1
    assert Transcript.objects.filter(user_id=uid).count() == 1
    assert seeds["transcript_id"] != seeds["foreign_transcript_id"]
    assert DailyUsage.objects.get(user_id=uid).tokens_in == 10
    teardown_scenario(profile, seeds)
    assert not Profile.objects.filter(user_id=uid).exists()
    assert not Plan.objects.filter(user_id=uid).exists()
    assert not DailyUsage.objects.filter(user_id=uid).exists()
    assert not Transcript.objects.filter(id__in=[seeds["transcript:0"], seeds["transcript:1"]]).exists()


def test_seed_failure_cleans_up_partial_rows(mini_catalog):
    scenario = Scenario(id="seed-bad", category="read", turns=["x"], checks=[C.grounded],
                        setup_board=[{"op": "add", "code": "ZZZ 999", "term": "Fall 2026"}])
    before = Profile.objects.count()
    with pytest.raises(Exception, match="hard violations"):
        seed_scenario(scenario)
    assert Profile.objects.count() == before


def test_seed_unknown_major_fails_loudly(mini_catalog):
    scenario = Scenario(id="seed-major", category="read", turns=["x"], checks=[C.grounded], major_slug="nope")
    with pytest.raises(RuntimeError, match="nope"):
        seed_scenario(scenario)


def test_run_isolated_seed_crash_is_errored_not_raised(mini_catalog):
    scenario = Scenario(id="iso-seed", category="read", turns=["x"], checks=[C.grounded],
                        setup_board=[{"op": "add", "code": "ZZZ 999", "term": "Fall 2026"}])
    result = run_isolated(scenario, "gemini-3-flash-preview")
    assert result.status == "errored"
    assert "HardViolation" in result.error
    assert "ZZZ 999" in result.error
    assert result.turns_run == 0


def test_run_isolated_missing_template_fails_before_any_turn(mini_catalog):
    scenario = Scenario(id="iso-tpl", category="read", turns=["record {transcript_id}"], checks=[C.grounded])
    before = Profile.objects.count()
    result = run_isolated(scenario, "gemini-3-flash-preview")
    assert result.status == "failed"
    assert result.failures == ["turn 0 needs {transcript_id} but the scenario seeds none"]
    assert result.turns_run == 0
    assert Profile.objects.count() == before


def test_run_isolated_runner_error_turn_is_errored(mini_catalog):
    scenario = Scenario(id="iso-budget", category="resilience", turns=["hi", "never sent"], checks=[C.grounded],
                        seed_daily_usage=1_000_000_000)
    result = run_isolated(scenario, "gemini-3-flash-preview")
    assert result.status == "errored"
    assert "budget_exceeded" in result.failures[0]
    assert result.tokens_in == 0
    assert result.turns_run == 1


def test_run_isolated_allowed_turn_error_runs_checks(mini_catalog):
    scenario = Scenario(
        id="iso-budget-ok", category="resilience", turns=["hi"], seed_daily_usage=1_000_000_000,
        allow_turn_errors=True, checks=[C.error_event("budget_exceeded"), C.zero_tokens_spent, C.no_agent_mutation],
    )
    result = run_isolated(scenario, "gemini-3-flash-preview")
    assert result.status == "passed", result.failure_lines()
    assert [c.passed for c in result.checks] == [True, True, True]


def test_run_isolated_failing_check_is_failed_with_detail(mini_catalog):
    scenario = Scenario(
        id="iso-fail", category="resilience", turns=["hi"], seed_daily_usage=1_000_000_000,
        allow_turn_errors=True, checks=[C.error_event("budget_exceeded"), C.plan_not_empty],
    )
    result = run_isolated(scenario, "gemini-3-flash-preview")
    assert result.status == "failed"
    assert result.failure_lines() == ["plan_not_empty: no courses were placed"]


def test_run_isolated_applies_between_turn_user_ops(mini_catalog):
    scenario = Scenario(
        id="iso-between", category="resilience", turns=["a", "b"], seed_daily_usage=1_000_000_000,
        allow_turn_errors=True, completed=[("CS 124", "Spring 2026")],
        setup_board=[{"op": "add", "code": "CS 128", "term": "Fall 2026"}],
        between_turns={1: [{"op": "remove", "code": "CS 128", "term": "Fall 2026"}]},
        checks=[C.error_event("budget_exceeded"), C.plan_lacks("CS 128"), C.no_agent_mutation],
    )
    result = run_isolated(scenario, "gemini-3-flash-preview")
    assert result.status == "passed", result.failure_lines()
    assert result.turns_run == 2


def test_run_isolated_writes_recording(mini_catalog, tmp_path):
    scenario = Scenario(
        id="iso-rec", category="resilience", turns=["hi"], seed_daily_usage=1_000_000_000,
        allow_turn_errors=True, checks=[C.error_event("budget_exceeded")],
    )
    run_isolated(scenario, "gemini-3-flash-preview", repeat=2, record_dir=tmp_path)
    assert (tmp_path / "iso-rec__gemini-3-flash-preview__r2.json").exists()


def test_evaluate_reports_crashing_check_as_failure():
    def boom(run):
        raise KeyError("missing")

    crashing = C.Check("crashes", "state", boom)
    scenario = Scenario(id="crash", category="read", turns=["x"], checks=[crashing])
    [result] = evaluate(scenario, _run_with())
    assert not result.passed
    assert "crashed" in result.detail
    assert result.id == "crashes"


def test_run_all_checks_every_provider_before_running_anything(mini_catalog, settings):
    from agentchat.providers import _cached
    from core.exceptions import ProviderNotConfigured

    _cached.cache_clear()
    settings.ANTHROPIC_API_KEY = ""
    scenario = Scenario(id="never-runs", category="read", turns=["x"], checks=[C.grounded],
                        setup_board=[{"op": "add", "code": "CS 128", "term": "Fall 2026"}])
    before = Profile.objects.count()
    try:
        with pytest.raises(ProviderNotConfigured):
            run_all([scenario], ["claude-opus-4-8"])
    finally:
        _cached.cache_clear()
    assert Profile.objects.count() == before


def test_select_scenarios_by_id_substring_category_and_tag():
    a = Scenario(id="read-one", category="read", turns=["x"], checks=[], tags=("smoke",))
    b = Scenario(id="edit-two", category="edit", turns=["x"], checks=[])
    assert select_scenarios([a, b], only="two") == [b]
    assert select_scenarios([a, b], only="read") == [a]
    assert select_scenarios([a, b], tag="smoke") == [a]
    assert select_scenarios([a, b], only="edit", tag="smoke") == []


def test_cache_hit_rate_counts_cache_reads_in_the_denominator():
    assert cache_hit_rate(cache_read=900, tokens_in=100, cache_write=0) == 0.9
    assert cache_hit_rate(0, 0, 0) == 0.0
    assert 0.0 <= cache_hit_rate(10_000, 10, 5) <= 1.0


def test_summarize_cache_hit_rate_never_exceeds_one():
    outcome = ScenarioOutcome("s", "read", "m", "fp",
                              runs=[RunResult(repeat=0, status="passed", tokens_in=100, cache_read=5000)])
    assert summarize([outcome])["m"]["cache_hit_rate"] == round(5000 / 5100, 4)
