from __future__ import annotations

import pytest

from evals.regression import (
    STATUSES,
    IncomparableResults,
    Thresholds,
    classify,
    compare,
)
from evals.results import SCHEMA_VERSION
from tests.eval_fixtures import outcome, results

P, F, E = "passed", "failed", "errored"


@pytest.mark.parametrize(
    ("baseline", "current", "expected"),
    [
        (1.0, 1.0, "stable"),
        (1.0, 0.0, "regressed"),
        (1.0, 1 / 3, "regressed"),
        (1.0, 2 / 3, "flaky"),
        (2 / 3, 1.0, "flaky"),
        (2 / 3, 0.0, "regressed"),
        (0.0, 0.0, "known_failing"),
        (0.0, 1.0, "improved"),
        (0.0, 2 / 3, "improved"),
        (1 / 3, 0.0, "flaky"),
        (1 / 3, 1 / 3, "flaky"),
    ],
)
def test_classify(baseline, current, expected):
    assert classify(baseline, current, Thresholds().pass_rate_tolerance) == expected


def test_classify_single_repeat_flip_is_a_regression():
    assert classify(1.0, 0.0, 0.34) == "regressed"
    assert classify(0.0, 1.0, 0.34) == "improved"


def _compare(base_outcomes, cur_outcomes, **kwargs):
    return compare(results(*base_outcomes, model="m"), results(*cur_outcomes), "m", **kwargs)


def test_every_status_is_produced_by_some_fixture():
    base = [
        outcome("stable", [P, P, P]),
        outcome("regressed", [P, P, P]),
        outcome("improved", [F, F, F]),
        outcome("flaky", [P, P, F]),
        outcome("known", [F, F, F]),
        outcome("changed", [P, P, P], fingerprint="old"),
        outcome("removed", [P]),
        outcome("errored", [P, P, P]),
    ]
    cur = [
        outcome("stable", [P, P, P]),
        outcome("regressed", [F, F, F]),
        outcome("improved", [P, P, P]),
        outcome("flaky", [P, F, P]),
        outcome("known", [F, F, F]),
        outcome("changed", [F, F, F], fingerprint="new"),
        outcome("new", [P]),
        outcome("errored", [P, E, P]),
    ]
    report = _compare(base, cur)
    statuses = {c.scenario_id: c.status for c in report.comparisons}
    assert statuses == {
        "stable": "stable", "regressed": "regressed", "improved": "improved", "flaky": "flaky",
        "known": "known_failing", "changed": "changed", "removed": "removed", "new": "new", "errored": "errored",
    }
    assert set(statuses.values()) == set(STATUSES)
    assert report.has_gating_failures


def test_only_regressed_and_errored_gate():
    for status_pair in [([P], [F]), ([P], [E])]:
        assert _compare([outcome("s", status_pair[0])], [outcome("s", status_pair[1])]).has_gating_failures
    for status_pair in [([F], [F]), ([F], [P]), ([P, F], [F, P])]:
        assert not _compare([outcome("s", status_pair[0])], [outcome("s", status_pair[1])]).has_gating_failures
    assert not _compare([outcome("s", [P], fingerprint="a")], [outcome("s", [F], fingerprint="b")]).has_gating_failures
    assert not _compare([], [outcome("s", [F])]).has_gating_failures


def test_check_changes_name_the_check_that_moved():
    base = [outcome("s", [P, P, P], check_id="token_never_in_prose")]
    cur = [outcome("s", [P, F, F], check_id="token_never_in_prose")]
    [comparison] = _compare(base, cur).comparisons
    assert comparison.status == "regressed"
    [change] = comparison.check_changes
    assert (change.id, change.baseline, change.current, change.direction) == ("token_never_in_prose", "3/3", "1/3", "worse")


def test_rate_labels():
    [comparison] = _compare([outcome("s", [P, P, P])], [outcome("s", [P])]).comparisons
    assert comparison.rate_label("baseline") == "3/3"
    assert comparison.rate_label("current") == "1/1"


def test_metric_warnings_on_cost_latency_and_tokens():
    base = [outcome("s", [P], cost=1000, latency=10, tokens_in=10_000)]
    cur = [outcome("s", [P], cost=2000, latency=30, tokens_in=20_000)]
    report = _compare(base, cur)
    [comparison] = report.comparisons
    joined = " ".join(comparison.metric_warnings)
    assert "cost +100%" in joined and "latency +200%" in joined and "tokens" in joined
    assert not report.has_gating_failures
    assert _compare(base, cur, fail_on_metrics=True).has_gating_failures


def test_metric_warnings_ignore_tiny_absolute_values():
    base = [outcome("s", [P], cost=10, latency=0.5, tokens_in=100, tokens_out=10)]
    cur = [outcome("s", [P], cost=40, latency=1.5, tokens_in=400, tokens_out=40)]
    [comparison] = _compare(base, cur).comparisons
    assert comparison.metric_warnings == []


def test_aggregate_cache_hit_drop_warns():
    base = [outcome("s", [P], tokens_in=1000, cache_read=9000)]
    cur = [outcome("s", [P], tokens_in=9000, cache_read=1000)]
    report = _compare(base, cur)
    assert report.aggregate["baseline"]["cache_hit_rate"] == 0.9
    assert report.aggregate["current"]["cache_hit_rate"] == 0.1
    assert any("cache hit rate" in w for w in report.aggregate_warnings)


def test_metrics_not_compared_for_changed_or_new_scenarios():
    base = [outcome("s", [P], fingerprint="a", cost=100)]
    cur = [outcome("s", [P], fingerprint="b", cost=10_000)]
    report = _compare(base, cur)
    assert report.comparisons[0].metric_warnings == []
    assert report.aggregate["scenarios"] == 0
    assert report.aggregate_warnings == []


def test_drift_reports_prompt_and_tool_changes():
    base = results(outcome("s", [P]), model="m")
    cur = results(outcome("s", [P]), meta={"prompt_sha256": "x" * 64, "git_sha": "b" * 40})
    drift = compare(base, cur, "m").drift
    assert any(d.startswith("prompt_sha256") for d in drift)
    assert any(d.startswith("git_sha") for d in drift)
    assert not any(d.startswith("tools_sha256") for d in drift)


def test_incomparable_schema_version():
    base = results(outcome("s", [P]), model="m")
    base["schema_version"] = SCHEMA_VERSION - 1
    with pytest.raises(IncomparableResults, match="schema_version"):
        compare(base, results(outcome("s", [P])), "m")


def test_incomparable_model():
    with pytest.raises(IncomparableResults, match="baseline is for model"):
        compare(results(outcome("s", [P]), model="other"), results(outcome("s", [P])), "m")


def test_incomparable_when_current_lacks_model():
    with pytest.raises(IncomparableResults, match="no outcomes"):
        compare(results(outcome("s", [P]), model="m"), results(outcome("s", [P], model="x")), "m")


def test_report_to_dict_is_serializable():
    import json

    report = _compare([outcome("s", [P])], [outcome("s", [F])])
    data = json.loads(json.dumps(report.to_dict()))
    assert data["counts"]["regressed"] == 1
    assert data["has_gating_failures"] is True
