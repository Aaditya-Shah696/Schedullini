from __future__ import annotations

import io
import json

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from agentchat.management.commands.run_evals import baseline_path, parse_repeats
from evals.results import load_results, write_json
from evals.scenarios import SCENARIOS
from tests.eval_fixtures import outcome, results

P, F, E = "passed", "failed", "errored"
MODEL = "gemini-3-flash-preview"
REAL_ID = SCENARIOS[0].id
OTHER_ID = SCENARIOS[1].id


def _call(*args, **kwargs) -> str:
    out = io.StringIO()
    call_command("run_evals", *args, stdout=out, stderr=io.StringIO(), **kwargs)
    return out.getvalue()


@pytest.fixture
def baseline_dir(tmp_path):
    directory = tmp_path / "baselines"
    write_json(baseline_path(directory, MODEL),
               results(outcome(REAL_ID, [P, P, P], model=MODEL), outcome(OTHER_ID, [F, F, F], model=MODEL), model=MODEL))
    return directory


def _current(tmp_path, *outcomes) -> str:
    path = tmp_path / "current.json"
    write_json(path, results(*outcomes))
    return str(path)


def test_parse_repeats():
    assert parse_repeats("3", ["a", "b"]) == {"a": 3, "b": 3}
    assert parse_repeats("a=3,b=1", ["a", "b"]) == {"a": 3, "b": 1}
    assert parse_repeats("2,a=5", ["a", "b"]) == {"a": 5, "b": 2}
    assert parse_repeats("", ["a"]) == {"a": 1}
    with pytest.raises(CommandError):
        parse_repeats("0", ["a"])


def test_baseline_path_sanitizes_model_ids(tmp_path):
    assert baseline_path(tmp_path, "us.anthropic/claude").name == "us.anthropic_claude.json"


def test_list_all_and_smoke():
    out = _call("--list")
    assert f"{len(SCENARIOS)} scenarios total" in out
    smoke = [s for s in SCENARIOS if "smoke" in s.tags]
    assert f"{len(smoke)} scenarios total" in _call("--list", "--tag", "smoke")


def test_compare_regression_exits_non_zero_and_names_the_scenario(tmp_path, baseline_dir):
    current = _current(tmp_path, outcome(REAL_ID, [F, F, F], model=MODEL), outcome(OTHER_ID, [F, F, F], model=MODEL))
    with pytest.raises(CommandError, match="regressions/errors vs baseline"):
        _call("--compare", current, "--baseline", str(baseline_dir))


def test_compare_known_failure_and_improvement_pass_the_gate(tmp_path, baseline_dir):
    current = _current(tmp_path, outcome(REAL_ID, [P, P, P], model=MODEL), outcome(OTHER_ID, [F, F, F], model=MODEL))
    assert "eval gate passed" in _call("--compare", current, "--baseline", str(baseline_dir))
    improved = _current(tmp_path, outcome(REAL_ID, [P, P, P], model=MODEL), outcome(OTHER_ID, [P, P, P], model=MODEL))
    out = _call("--compare", improved, "--baseline", str(baseline_dir))
    assert "improved=1" in out


def test_compare_errored_run_gates(tmp_path, baseline_dir):
    current = _current(tmp_path, outcome(REAL_ID, [P, E, P], model=MODEL))
    with pytest.raises(CommandError):
        _call("--compare", current, "--baseline", str(baseline_dir))


def test_fail_on_any_gates_known_failures(tmp_path, baseline_dir):
    current = _current(tmp_path, outcome(REAL_ID, [P, P, P], model=MODEL), outcome(OTHER_ID, [F, F, F], model=MODEL))
    with pytest.raises(CommandError, match="not passing"):
        _call("--compare", current, "--baseline", str(baseline_dir), "--fail-on", "any")


def test_compare_without_baseline_gates_on_any_failure(tmp_path):
    current = _current(tmp_path, outcome(REAL_ID, [F], model=MODEL))
    with pytest.raises(CommandError, match="not passing"):
        _call("--compare", current)
    assert "eval gate passed" in _call("--compare", _current(tmp_path, outcome(REAL_ID, [P], model=MODEL)))


def test_model_without_baseline_file_gates_on_any_failure(tmp_path, baseline_dir):
    current = _current(tmp_path, outcome(REAL_ID, [F], model="claude-opus-4-8"))
    with pytest.raises(CommandError, match="claude-opus-4-8: 1 scenario"):
        _call("--compare", current, "--baseline", str(baseline_dir))


def test_metric_gate_only_with_flag(tmp_path, baseline_dir):
    current = _current(tmp_path, outcome(REAL_ID, [P, P, P], model=MODEL, cost=10_000),
                       outcome(OTHER_ID, [F, F, F], model=MODEL))
    assert "eval gate passed" in _call("--compare", current, "--baseline", str(baseline_dir))
    with pytest.raises(CommandError):
        _call("--compare", current, "--baseline", str(baseline_dir), "--fail-on-metrics")


def test_report_and_github_step_summary(tmp_path, baseline_dir, monkeypatch):
    summary = tmp_path / "step_summary.md"
    summary.write_text("existing\n", encoding="utf-8")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    report = tmp_path / "out" / "report.md"
    current = _current(tmp_path, outcome(REAL_ID, [F, F, F], model=MODEL), outcome(OTHER_ID, [F, F, F], model=MODEL))
    with pytest.raises(CommandError):
        _call("--compare", current, "--baseline", str(baseline_dir), "--report", str(report))
    text = report.read_text(encoding="utf-8")
    assert "# Agent eval results" in text
    assert f"## `{MODEL}` vs baseline — ❌ gating failures" in text
    assert "### Regressions (1)" in text
    assert f"`{REAL_ID}`" in text and "3/3 | 0/3" in text
    assert "### Known failing (1)" in text
    step = summary.read_text(encoding="utf-8")
    assert step.startswith("existing\n") and "# Agent eval results" in step


def test_update_baseline_from_existing_results_merges(tmp_path, baseline_dir):
    current = _current(tmp_path, outcome(OTHER_ID, [P, P, P], model=MODEL))
    out = _call("--compare", current, "--baseline", str(baseline_dir), "--update-baseline")
    assert "1 updated, 2 total" in out
    merged = load_results(baseline_path(baseline_dir, MODEL))
    by_id = {o["scenario_id"]: o for o in merged["outcomes"]}
    assert by_id[OTHER_ID]["pass_rate"] == 1.0
    assert by_id[REAL_ID]["pass_rate"] == 1.0


def test_update_baseline_drops_scenarios_that_no_longer_exist(tmp_path):
    directory = tmp_path / "bl"
    write_json(baseline_path(directory, MODEL),
               results(outcome("deleted-scenario", [P], model=MODEL), outcome(REAL_ID, [P], model=MODEL), model=MODEL))
    _call("--compare", _current(tmp_path, outcome(OTHER_ID, [P], model=MODEL)), "--baseline", str(directory),
          "--update-baseline")
    ids = {o["scenario_id"] for o in load_results(baseline_path(directory, MODEL))["outcomes"]}
    assert ids == {REAL_ID, OTHER_ID}


def test_update_baseline_refuses_errored_runs(tmp_path):
    directory = tmp_path / "bl"
    with pytest.raises(CommandError, match="refusing to baseline"):
        _call("--compare", _current(tmp_path, outcome(REAL_ID, [P, E], model=MODEL)), "--baseline", str(directory),
              "--update-baseline")
    assert not baseline_path(directory, MODEL).exists()


def test_update_baseline_requires_baseline_dir(tmp_path):
    with pytest.raises(CommandError, match="--baseline"):
        _call("--compare", _current(tmp_path, outcome(REAL_ID, [P], model=MODEL)), "--update-baseline")


def test_update_baseline_does_not_gate_on_failures(tmp_path):
    directory = tmp_path / "bl"
    out = _call("--compare", _current(tmp_path, outcome(REAL_ID, [F], model=MODEL)), "--baseline", str(directory),
                "--update-baseline")
    assert "not gating because --update-baseline" in out
    assert baseline_path(directory, MODEL).exists()


def test_compare_rejects_unreadable_or_old_results(tmp_path):
    old = tmp_path / "old.json"
    old.write_text(json.dumps({"outcomes": []}), encoding="utf-8")
    with pytest.raises(CommandError, match="schema_version"):
        _call("--compare", str(old))
    with pytest.raises(CommandError):
        _call("--compare", str(tmp_path / "missing.json"))


def test_compare_rejects_baseline_for_wrong_model(tmp_path):
    directory = tmp_path / "bl"
    write_json(baseline_path(directory, MODEL), results(outcome(REAL_ID, [P], model="other"), model="other"))
    with pytest.raises(CommandError, match="baseline is for model"):
        _call("--compare", _current(tmp_path, outcome(REAL_ID, [P], model=MODEL)), "--baseline", str(directory))


@pytest.mark.django_db
def test_live_run_without_provider_key_fails_loudly(settings):
    from agentchat.providers import _cached

    _cached.cache_clear()
    settings.ANTHROPIC_API_KEY = ""
    try:
        with pytest.raises(CommandError, match="ANTHROPIC_API_KEY"):
            _call("--models", "claude-opus-4-8", "--only", REAL_ID)
    finally:
        _cached.cache_clear()


def test_selection_matching_nothing_fails():
    with pytest.raises(CommandError, match="matched no scenarios"):
        _call("--models", MODEL, "--only", "no-such-scenario-anywhere")
