from __future__ import annotations

from dataclasses import asdict, dataclass, field

from evals.results import (
    SCHEMA_VERSION,
    ScenarioOutcome,
    cache_hit_rate,
    outcomes_from_results,
)

STATUSES = ("regressed", "errored", "improved", "flaky", "known_failing", "stable", "changed", "new", "removed")
GATING_STATUSES = ("regressed", "errored")
COMPARED_STATUSES = ("regressed", "improved", "flaky", "known_failing", "stable")
DRIFT_KEYS = ("prompt_sha256", "tools_sha256", "git_sha")


class IncomparableResults(ValueError):
    pass


@dataclass(frozen=True)
class Thresholds:
    pass_rate_tolerance: float = 0.34
    cost_rel: float = 0.25
    latency_rel: float = 0.50
    tokens_rel: float = 0.30
    cache_hit_drop: float = 0.10
    min_cost_millicents: float = 50.0
    min_latency_s: float = 2.0
    min_tokens: float = 2000.0


@dataclass
class CheckChange:
    id: str
    baseline: str
    current: str
    direction: str


@dataclass
class ScenarioComparison:
    scenario_id: str
    category: str
    status: str
    baseline_rate: float | None = None
    current_rate: float | None = None
    baseline_runs: int = 0
    current_runs: int = 0
    check_changes: list[CheckChange] = field(default_factory=list)
    metric_warnings: list[str] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)

    def rate_label(self, which: str) -> str:
        rate = self.baseline_rate if which == "baseline" else self.current_rate
        runs = self.baseline_runs if which == "baseline" else self.current_runs
        if rate is None:
            return "—"
        return f"{round(rate * runs)}/{runs}"


@dataclass
class RegressionReport:
    model: str
    comparisons: list[ScenarioComparison]
    aggregate: dict
    aggregate_warnings: list[str]
    drift: list[str]
    fail_on_metrics: bool = False

    def by_status(self, status: str) -> list[ScenarioComparison]:
        return [c for c in self.comparisons if c.status == status]

    def counts(self) -> dict[str, int]:
        return {s: len(self.by_status(s)) for s in STATUSES}

    @property
    def metric_warning_count(self) -> int:
        return len(self.aggregate_warnings) + sum(len(c.metric_warnings) for c in self.comparisons)

    @property
    def has_gating_failures(self) -> bool:
        if any(c.status in GATING_STATUSES for c in self.comparisons):
            return True
        return self.fail_on_metrics and self.metric_warning_count > 0

    def to_dict(self) -> dict:
        return {
            "model": self.model,
            "counts": self.counts(),
            "has_gating_failures": self.has_gating_failures,
            "drift": self.drift,
            "aggregate": self.aggregate,
            "aggregate_warnings": self.aggregate_warnings,
            "comparisons": [asdict(c) for c in self.comparisons],
        }


def classify(baseline_rate: float, current_rate: float, tolerance: float) -> str:
    if baseline_rate == 1.0 and current_rate == 0.0:
        return "regressed"
    if current_rate < baseline_rate - tolerance:
        return "regressed"
    if baseline_rate == 0.0 and current_rate == 1.0:
        return "improved"
    if current_rate > baseline_rate + tolerance:
        return "improved"
    if baseline_rate == 0.0 and current_rate == 0.0:
        return "known_failing"
    if 0.0 < baseline_rate < 1.0 or 0.0 < current_rate < 1.0:
        return "flaky"
    return "stable"


def _rate(entry: dict) -> float:
    return entry["passed"] / entry["total"] if entry.get("total") else 0.0


def _check_changes(base: ScenarioOutcome, cur: ScenarioOutcome, tolerance: float) -> list[CheckChange]:
    base_rates, cur_rates = base.check_rates(), cur.check_rates()
    changes: list[CheckChange] = []
    for check_id in sorted(set(base_rates) & set(cur_rates)):
        b, c = base_rates[check_id], cur_rates[check_id]
        delta = _rate(c) - _rate(b)
        if abs(delta) > tolerance or (_rate(b) == 1.0 and _rate(c) == 0.0) or (_rate(b) == 0.0 and _rate(c) == 1.0):
            changes.append(CheckChange(
                id=check_id,
                baseline=f"{b['passed']}/{b['total']}",
                current=f"{c['passed']}/{c['total']}",
                direction="worse" if delta < 0 else "better",
            ))
    return changes


def _relative_warning(label: str, base: float, cur: float, rel: float, minimum: float, unit: str = "") -> str | None:
    if base < minimum or base <= 0:
        return None
    change = (cur - base) / base
    if change > rel:
        return f"{label} +{change:.0%} ({base:g}{unit} → {cur:g}{unit})"
    return None


def _metric_warnings(base: ScenarioOutcome, cur: ScenarioOutcome, t: Thresholds) -> list[str]:
    bm, cm = base.medians(), cur.medians()
    warnings = [
        _relative_warning("cost", bm["cost_millicents"], cm["cost_millicents"], t.cost_rel, t.min_cost_millicents, "m¢"),
        _relative_warning("latency", bm["latency_s"], cm["latency_s"], t.latency_rel, t.min_latency_s, "s"),
        _relative_warning(
            "tokens", bm["tokens_in"] + bm["tokens_out"], cm["tokens_in"] + cm["tokens_out"], t.tokens_rel, t.min_tokens
        ),
    ]
    return [w for w in warnings if w]


def _aggregate(pairs: list[tuple[ScenarioOutcome, ScenarioOutcome]]) -> dict:
    def side(index: int) -> dict:
        medians = [p[index].medians() for p in pairs]
        n = max(len(medians), 1)
        cost = sum(m["cost_millicents"] for m in medians)
        latency = sum(m["latency_s"] for m in medians) / n
        hit = cache_hit_rate(
            sum(m["cache_read"] for m in medians),
            sum(m["tokens_in"] for m in medians),
            sum(m["cache_write"] for m in medians),
        )
        return {"cost_millicents": round(cost, 2), "avg_latency_s": round(latency, 2), "cache_hit_rate": round(hit, 4)}

    return {"scenarios": len(pairs), "baseline": side(0), "current": side(1)}


def _aggregate_warnings(aggregate: dict, t: Thresholds) -> list[str]:
    b, c = aggregate["baseline"], aggregate["current"]
    warnings = [
        _relative_warning("total cost", b["cost_millicents"], c["cost_millicents"], t.cost_rel, t.min_cost_millicents, "m¢"),
        _relative_warning("avg latency", b["avg_latency_s"], c["avg_latency_s"], t.latency_rel, t.min_latency_s, "s"),
    ]
    drop = b["cache_hit_rate"] - c["cache_hit_rate"]
    if drop > t.cache_hit_drop:
        warnings.append(f"cache hit rate −{drop * 100:.1f}pp ({b['cache_hit_rate']:.1%} → {c['cache_hit_rate']:.1%})")
    return [w for w in warnings if w]


def _drift(baseline_meta: dict, current_meta: dict) -> list[str]:
    out = []
    for key in DRIFT_KEYS:
        b, c = baseline_meta.get(key), current_meta.get(key)
        if b and c and b != c:
            out.append(f"{key} changed since baseline ({str(b)[:12]} → {str(c)[:12]})")
    return out


def compare(
    baseline: dict,
    current: dict,
    model: str,
    thresholds: Thresholds | None = None,
    fail_on_metrics: bool = False,
) -> RegressionReport:
    t = thresholds or Thresholds()
    for name, data in (("baseline", baseline), ("current", current)):
        version = data.get("schema_version")
        if version != SCHEMA_VERSION:
            raise IncomparableResults(f"{name} results have schema_version {version!r}, expected {SCHEMA_VERSION}")
    baseline_model = baseline.get("model") or next(iter(baseline.get("meta", {}).get("models", [])), None)
    if baseline_model and baseline_model != model:
        raise IncomparableResults(f"baseline is for model {baseline_model!r}, not {model!r}")

    base = {o.scenario_id: o for o in outcomes_from_results(baseline) if o.model == model}
    cur = {o.scenario_id: o for o in outcomes_from_results(current) if o.model == model}
    if not cur:
        raise IncomparableResults(f"current results contain no outcomes for model {model!r}")

    comparisons: list[ScenarioComparison] = []
    pairs: list[tuple[ScenarioOutcome, ScenarioOutcome]] = []
    for scenario_id in sorted(set(base) | set(cur)):
        b, c = base.get(scenario_id), cur.get(scenario_id)
        if c is None:
            comparisons.append(ScenarioComparison(
                scenario_id, b.category, "removed", baseline_rate=b.pass_rate, baseline_runs=b.run_count,
            ))
            continue
        entry = ScenarioComparison(
            scenario_id, c.category, "new", current_rate=c.pass_rate, current_runs=c.run_count,
            failures=c.failure_lines(),
        )
        if b is not None:
            entry.baseline_rate, entry.baseline_runs = b.pass_rate, b.run_count
        if c.errored:
            entry.status = "errored"
        elif b is None:
            entry.status = "new"
        elif b.fingerprint != c.fingerprint:
            entry.status = "changed"
        else:
            entry.status = classify(b.pass_rate, c.pass_rate, t.pass_rate_tolerance)
        if b is not None and entry.status in COMPARED_STATUSES:
            entry.check_changes = _check_changes(b, c, t.pass_rate_tolerance)
            entry.metric_warnings = _metric_warnings(b, c, t)
            pairs.append((b, c))
        comparisons.append(entry)

    aggregate = _aggregate(pairs)
    return RegressionReport(
        model=model,
        comparisons=comparisons,
        aggregate=aggregate,
        aggregate_warnings=_aggregate_warnings(aggregate, t) if pairs else [],
        drift=_drift(baseline.get("meta", {}), current.get("meta", {})),
        fail_on_metrics=fail_on_metrics,
    )
