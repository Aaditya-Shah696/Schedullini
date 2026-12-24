from __future__ import annotations

from evals.regression import RegressionReport, ScenarioComparison
from evals.results import ScenarioOutcome

MAX_DETAIL = 220
SECTION_ORDER = (
    ("regressed", "Regressions"),
    ("errored", "Errored"),
    ("improved", "Improvements"),
    ("flaky", "Flaky"),
    ("known_failing", "Known failing"),
    ("changed", "Changed scenarios (re-baseline needed)"),
    ("new", "New scenarios"),
    ("removed", "Removed scenarios"),
)


def _cell(text: str, limit: int = MAX_DETAIL) -> str:
    text = " ".join(str(text).split()).replace("|", "\\|")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _dollars(millicents: float) -> str:
    return f"${millicents / 100_000:.4f}"


def _summary_table(summary: dict[str, dict]) -> list[str]:
    lines = [
        "| model | scenarios | runs | passed | failed | errored | mean pass rate | cost | cost/run | cache hit | avg latency |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for model, m in summary.items():
        lines.append(
            f"| `{model}` | {m['scenarios']} | {m['runs']} | {m['passed']} | {m['failed']} | {m['errored']} | "
            f"{m['mean_pass_rate']:.0%} | {_dollars(m['cost_millicents'])} | "
            f"{_dollars(m['cost_per_run_millicents'])} | {m['cache_hit_rate']:.0%} | {m['avg_latency_s']}s |"
        )
    return lines


def _comparison_rows(rows: list[ScenarioComparison], status: str) -> list[str]:
    lines = ["| scenario | category | baseline | current | detail |", "|---|---|---:|---:|---|"]
    for c in rows:
        detail_parts = [f"`{ch.id}` {ch.baseline}→{ch.current}" for ch in c.check_changes]
        if status in ("regressed", "errored", "known_failing", "flaky", "new", "changed") and c.failures:
            detail_parts += c.failures[:2]
        lines.append(
            f"| `{c.scenario_id}` | {c.category} | {c.rate_label('baseline')} | {c.rate_label('current')} | "
            f"{_cell('; '.join(detail_parts)) or '—'} |"
        )
    return lines


def render_regression(report: RegressionReport) -> list[str]:
    counts = report.counts()
    verdict = "❌ gating failures" if report.has_gating_failures else "✅ no regressions"
    lines = [f"## `{report.model}` vs baseline — {verdict}", ""]
    lines.append(" · ".join(f"{label.split(' (')[0].lower()}: {counts[s]}" for s, label in SECTION_ORDER)
                 + f" · stable: {counts['stable']}")
    lines.append("")
    if report.drift:
        lines.append("**Drift since baseline:** " + "; ".join(report.drift))
        lines.append("")
    for status, title in SECTION_ORDER:
        rows = report.by_status(status)
        if not rows:
            continue
        lines += [f"### {title} ({len(rows)})", "", *_comparison_rows(rows, status), ""]
    warnings = list(report.aggregate_warnings)
    warnings += [f"`{c.scenario_id}`: {w}" for c in report.comparisons for w in c.metric_warnings]
    if warnings:
        gate = " (gating)" if report.fail_on_metrics else " (warning only)"
        lines += [f"### Metric warnings{gate} ({len(warnings)})", "", *[f"- {w}" for w in warnings], ""]
    agg = report.aggregate
    if agg.get("scenarios"):
        b, c = agg["baseline"], agg["current"]
        lines += [
            (f"Compared {agg['scenarios']} scenarios on medians — cost {_dollars(b['cost_millicents'])} → "
            f"{_dollars(c['cost_millicents'])}, avg latency {b['avg_latency_s']}s → {c['avg_latency_s']}s, "
            f"cache hit {b['cache_hit_rate']:.0%} → {c['cache_hit_rate']:.0%}."),
            "",
        ]
    return lines


def render_failures(outcomes: list[ScenarioOutcome], model: str) -> list[str]:
    failing = [o for o in outcomes if o.model == model and not o.passed]
    if not failing:
        return [f"## `{model}` — ✅ all scenarios passed", ""]
    lines = [f"## `{model}` — {len(failing)} scenario(s) not passing", "",
             "| scenario | category | passed | detail |", "|---|---|---:|---|"]
    for o in failing:
        lines.append(
            f"| `{o.scenario_id}` | {o.category} | {o.passed_runs}/{o.run_count} | "
            f"{_cell('; '.join(o.failure_lines()[:3])) or '—'} |"
        )
    return lines + [""]


def render_markdown(results: dict, reports: dict[str, RegressionReport] | None = None) -> str:
    reports = reports or {}
    meta = results.get("meta", {})
    outcomes = [ScenarioOutcome.from_dict(o) for o in results.get("outcomes", [])]
    lines = ["# Agent eval results", ""]
    lines.append(
        f"git `{str(meta.get('git_sha', 'unknown'))[:12]}`{' (dirty)' if meta.get('git_dirty') else ''} · "
        f"prompt `{str(meta.get('prompt_sha256', ''))[:12]}` · tools `{str(meta.get('tools_sha256', ''))[:12]}` · "
        f"repeats {meta.get('repeats', {})} · ran {meta.get('ran_at', '?')}"
    )
    if meta.get("only") or meta.get("tag"):
        lines.append(f"selection: only={meta.get('only') or '—'} tag={meta.get('tag') or '—'}")
    lines += ["", *_summary_table(results.get("summary", {})), ""]
    for model in results.get("summary", {}):
        if model in reports:
            lines += render_regression(reports[model])
        else:
            lines += render_failures(outcomes, model)
    return "\n".join(lines).rstrip() + "\n"
