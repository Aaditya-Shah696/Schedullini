from __future__ import annotations

import json

import pytest

from evals import checks as C
from evals.harness import Scenario
from evals.results import (
    SCHEMA_VERSION,
    ResultsWriter,
    RunResult,
    ScenarioOutcome,
    jsonl_path_for,
    load_results,
    merge_results,
    outcomes_from_results,
    prompt_sha256,
    recover_from_jsonl,
    results_for_model,
    run_metadata,
    safe_model_name,
    scenario_fingerprint,
    summarize,
    tools_sha256,
)
from tests.eval_fixtures import outcome, results, run


def test_run_result_rejects_unknown_status():
    with pytest.raises(ValueError):
        RunResult(repeat=0, status="green")


def test_run_result_round_trip():
    original = run(status="failed", checks={"grounded": False, "no_agent_mutation": True}, failures=["x"])
    assert RunResult.from_dict(json.loads(json.dumps(original.to_dict()))) == original


def test_run_result_failure_lines_include_failures_failed_checks_and_error():
    r = run(status="failed", checks={"grounded": False, "plan_has": True}, failures=["turn 0 errored"], error="boom")
    assert r.failure_lines() == ["turn 0 errored", "grounded: grounded failed", "boom"]


def test_outcome_pass_rate_and_check_rates():
    o = outcome("s", ["passed", "failed", "passed"])
    assert o.pass_rate == pytest.approx(2 / 3)
    assert not o.passed
    assert o.check_rates() == {"grounded": {"passed": 2, "total": 3}}


def test_outcome_errored_and_medians():
    o = ScenarioOutcome("s", "read", "m", "fp", runs=[
        run(cost=100, latency=1), run(cost=300, latency=9), run(status="errored", cost=200, latency=2),
    ])
    assert o.errored
    assert o.errored_runs == 1
    assert o.medians()["cost_millicents"] == 200
    assert o.medians()["latency_s"] == 2
    assert o.totals()["cost_millicents"] == 600


def test_outcome_round_trip():
    o = outcome("s", ["passed", "failed"])
    o.tags = ["smoke"]
    back = ScenarioOutcome.from_dict(json.loads(json.dumps(o.to_dict())))
    assert back.to_dict() == o.to_dict()


def test_summarize_classifies_passed_failed_errored():
    summary = summarize([
        outcome("a", ["passed"]),
        outcome("b", ["passed", "failed"]),
        outcome("c", ["passed", "errored"]),
        outcome("d", ["passed"], model="other"),
    ])
    m = summary["m"]
    assert (m["scenarios"], m["passed"], m["failed"], m["errored"], m["runs"]) == (3, 1, 1, 1, 5)
    assert m["mean_pass_rate"] == pytest.approx((1 + 0.5 + 0.5) / 3, abs=1e-4)
    assert summary["other"]["scenarios"] == 1


def _scenario(**overrides) -> Scenario:
    base = {"id": "fp", "category": "read", "turns": ["hello"], "checks": [C.grounded, C.no_agent_mutation]}
    base.update(overrides)
    return Scenario(**base)


def test_fingerprint_is_stable():
    assert scenario_fingerprint(_scenario()) == scenario_fingerprint(_scenario())
    assert _scenario().fingerprint == scenario_fingerprint(_scenario())


@pytest.mark.parametrize(
    "change",
    [
        {"turns": ["hello!"]},
        {"checks": [C.grounded]},
        {"checks": [C.no_agent_mutation, C.grounded]},
        {"setup_board": [{"op": "add", "code": "CS 128", "term": "Fall 2026"}]},
        {"completed": [("CS 124", "Spring 2026")]},
        {"profile": {"max_credits": 12}},
        {"between_turns": {1: []}},
        {"seed_transcripts": [{"status": "parsed"}]},
        {"seed_daily_usage": 5},
        {"major_slug": "computer-science-mathematics"},
        {"allow_turn_errors": True},
    ],
)
def test_fingerprint_changes_with_behavioral_fields(change):
    assert scenario_fingerprint(_scenario(**change)) != scenario_fingerprint(_scenario())


@pytest.mark.parametrize("change", [{"description": "now documented"}, {"tags": ("smoke",)}, {"id": "renamed"}])
def test_fingerprint_ignores_non_behavioral_fields(change):
    assert scenario_fingerprint(_scenario(**change)) == scenario_fingerprint(_scenario())


def test_prompt_and_tool_hashes_are_deterministic_hex():
    assert prompt_sha256() == prompt_sha256()
    assert tools_sha256() == tools_sha256()
    assert len(prompt_sha256()) == 64
    int(tools_sha256(), 16)


def test_run_metadata_shape():
    meta = run_metadata(["gemini-3-flash-preview", "claude-opus-4-8"], {"gemini-3-flash-preview": 3}, tag="smoke",
                        scenario_count=13)
    assert meta["schema_version"] == SCHEMA_VERSION
    assert meta["providers"] == {"gemini-3-flash-preview": "gemini", "claude-opus-4-8": "anthropic"}
    assert meta["tag"] == "smoke"
    assert meta["scenario_count"] == 13
    assert meta["git_sha"]
    assert meta["prompt_sha256"] == prompt_sha256()


def test_run_metadata_survives_missing_git(monkeypatch):
    import evals.results as results_module

    monkeypatch.setattr(results_module, "_git", lambda *args: "")
    meta = run_metadata(["m"], {"m": 1})
    assert meta["git_sha"] == "unknown"
    assert meta["git_dirty"] is False


def test_safe_model_name():
    assert safe_model_name("gemini-3-flash-preview") == "gemini-3-flash-preview"
    assert safe_model_name("us.anthropic/claude:x") == "us.anthropic_claude_x"


def test_results_writer_streams_and_finalizes(tmp_path):
    out = tmp_path / "r.json"
    writer = ResultsWriter(out, {"schema_version": SCHEMA_VERSION, "models": ["m"]})
    o = outcome("s", ["passed", "failed"])
    for r in o.runs:
        writer.write_run("s", "read", "m", "fp-s", ["smoke"], r)
    final = writer.finalize([o])
    assert jsonl_path_for(out).exists()
    loaded = load_results(out)
    assert loaded == final
    assert loaded["summary"]["m"]["scenarios"] == 1
    recovered = recover_from_jsonl(jsonl_path_for(out))
    [rec] = outcomes_from_results(recovered)
    assert rec.run_count == 2
    assert rec.tags == ["smoke"]


def test_jsonl_recovery_tolerates_a_truncated_last_line(tmp_path):
    out = tmp_path / "r.json"
    writer = ResultsWriter(out, {"schema_version": SCHEMA_VERSION})
    for i in range(3):
        writer.write_run(f"s{i}", "read", "m", "fp", [], run())
    with open(jsonl_path_for(out), "a", encoding="utf-8") as fh:
        fh.write('{"type": "run", "scenario_id": "half')
    recovered = load_results(jsonl_path_for(out))
    assert sorted(o.scenario_id for o in outcomes_from_results(recovered)) == ["s0", "s1", "s2"]


def test_load_results_rejects_other_schema_versions(tmp_path):
    path = tmp_path / "old.json"
    path.write_text(json.dumps({"models": ["m"], "outcomes": []}), encoding="utf-8")
    with pytest.raises(ValueError, match="schema_version"):
        load_results(path)


def test_results_for_model_filters_outcomes():
    data = results(outcome("a", ["passed"]), outcome("b", ["passed"], model="other"))
    filtered = results_for_model(data, "other")
    assert filtered["model"] == "other"
    assert [o["scenario_id"] for o in filtered["outcomes"]] == ["b"]
    assert list(filtered["summary"]) == ["other"]


def test_merge_results_replaces_updated_keeps_others_and_drops_removed():
    existing = results(outcome("a", ["passed"]), outcome("b", ["failed"]), outcome("gone", ["passed"]), model="m")
    update = results(outcome("b", ["passed", "passed"]), outcome("c", ["passed"]), model="m")
    merged = merge_results(existing, update, keep_ids={"a", "b", "c"})
    by_id = {o.scenario_id: o for o in outcomes_from_results(merged)}
    assert sorted(by_id) == ["a", "b", "c"]
    assert by_id["b"].run_count == 2
    assert merged["model"] == "m"
    assert merged["summary"]["m"]["scenarios"] == 3


def test_merge_results_without_existing_baseline():
    update = results(outcome("a", ["passed"]), model="m")
    merged = merge_results(None, update, keep_ids={"a"})
    assert [o["scenario_id"] for o in merged["outcomes"]] == ["a"]
