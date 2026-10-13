"""Run the scripted advising eval set against one or more models.

    python manage.py run_evals                                    # selected provider's default model
    python manage.py run_evals --models gemini-3-flash-preview,claude-opus-4-8   # cross-provider compare
    python manage.py run_evals --only redteam --repeats 3         # one category or id, 3 runs each
    python manage.py run_evals --tag smoke --baseline evals/baselines           # gate on regressions
    python manage.py run_evals --baseline evals/baselines --update-baseline     # refresh baselines
    python manage.py run_evals --compare eval-results.json --baseline evals/baselines   # no API calls
    python manage.py run_evals --compare eval-results.json --baseline evals/baselines --update-baseline
    python manage.py run_evals --validate                         # scenario sanity check, no API calls

Each model routes to its provider by id prefix. A model whose provider key
is unset exits non-zero (house rule — evals never pass on a mock). See
evals/README.md for the regression rules and the baseline workflow.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from core.exceptions import ProviderNotConfigured
from evals.harness import run_all, select_scenarios
from evals.regression import IncomparableResults, RegressionReport, Thresholds, compare
from evals.report import render_markdown
from evals.results import (
    ResultsWriter,
    build_results,
    load_results,
    merge_results,
    outcomes_from_results,
    results_for_model,
    run_metadata,
    safe_model_name,
    write_json,
)
from evals.scenarios import SCENARIOS


def parse_repeats(raw: str, models: list[str]) -> dict[str, int]:
    raw = (raw or "1").strip()
    default = 1
    overrides: dict[str, int] = {}
    for part in [p.strip() for p in raw.split(",") if p.strip()]:
        if "=" in part:
            model, _, count = part.partition("=")
            overrides[model.strip()] = int(count)
        else:
            default = int(part)
    counts = {m: overrides.get(m, default) for m in models}
    bad = {m: c for m, c in counts.items() if c < 1}
    if bad:
        raise CommandError(f"--repeats must be >= 1, got {bad}")
    return counts


def baseline_path(directory: str | Path, model: str) -> Path:
    return Path(directory) / f"{safe_model_name(model)}.json"


class Command(BaseCommand):
    help = "Run the scripted agent eval scenarios against the live provider."

    def add_arguments(self, parser):
        parser.add_argument(
            "--models",
            default="",
            help="Comma-separated model ids to compare (default: settings.AGENT_MODEL).",
        )
        parser.add_argument("--only", default="", help="Run only scenarios whose id or category matches.")
        parser.add_argument("--tag", default="", help="Run only scenarios carrying this tag (e.g. smoke).")
        parser.add_argument(
            "--repeats", default="1",
            help="Runs per scenario: '3', or per model 'gemini-3-flash-preview=3,claude-opus-4-8=1' (default 1).",
        )
        parser.add_argument("--out", default="", help="Write full JSON results here (plus a streaming .jsonl).")
        parser.add_argument("--report", default="", help="Write a markdown report here (also $GITHUB_STEP_SUMMARY).")
        parser.add_argument("--record-dir", default="", help="Write one transcript recording per run here.")
        parser.add_argument("--baseline", default="", help="Directory of per-model baseline JSON files.")
        parser.add_argument("--update-baseline", action="store_true", help="Write this run as the new baselines.")
        parser.add_argument(
            "--fail-on", choices=("regression", "any"), default="",
            help="Exit non-zero on regressions only (default with --baseline) or on any failing scenario.",
        )
        parser.add_argument("--fail-on-metrics", action="store_true", help="Cost/latency/token warnings also gate.")
        parser.add_argument("--compare", default="", help="Compare an existing results file; makes no API calls.")
        parser.add_argument("--list", action="store_true", help="List scenarios and exit (no API calls).")
        parser.add_argument("--validate", action="store_true", help="Validate scenarios against the DB (no API calls).")

    def handle(self, *args, **options):
        if options["list"]:
            return self._list(options)
        if options["validate"]:
            return self._validate()
        if options["update_baseline"] and not options["baseline"]:
            raise CommandError("--update-baseline needs --baseline DIR")
        if options["compare"]:
            try:
                results = load_results(options["compare"])
            except (OSError, ValueError) as e:
                raise CommandError(str(e))
        else:
            results = self._run(options)
        self._finish(results, options)

    def _list(self, options):
        selected = select_scenarios(SCENARIOS, only=options["only"], tag=options["tag"])
        for s in selected:
            tags = f" ({', '.join(s.tags)})" if s.tags else ""
            self.stdout.write(f"{s.id:42s} [{s.category}] {len(s.turns)} turn(s){tags}")
        self.stdout.write(f"\n{len(selected)} scenarios total")

    def _validate(self):
        from evals.validate import validate_all

        problems = validate_all()
        for p in problems:
            self.stdout.write(self.style.ERROR(f"- {p}"))
        if problems:
            raise CommandError(f"{len(problems)} scenario problem(s)")
        self.stdout.write(self.style.SUCCESS(f"all {len(SCENARIOS)} scenarios valid"))

    def _run(self, options) -> dict:
        models = [m.strip() for m in options["models"].split(",") if m.strip()]
        if not models:
            from agentchat.providers import default_model_for

            models = [settings.AGENT_MODEL or default_model_for(settings.LLM_PROVIDER)]
        repeats = parse_repeats(options["repeats"], models)
        selected = select_scenarios(SCENARIOS, only=options["only"], tag=options["tag"])
        if not selected:
            raise CommandError(f"--only {options['only']!r} --tag {options['tag']!r} matched no scenarios")

        meta = run_metadata(models, repeats, only=options["only"], tag=options["tag"], scenario_count=len(selected))
        writer = ResultsWriter(options["out"], meta) if options["out"] else None

        def on_run(scenario, model, result):
            mark = {"passed": self.style.SUCCESS("PASS"), "failed": self.style.ERROR("FAIL"),
                    "errored": self.style.ERROR("ERR ")}[result.status]
            self.stdout.write(
                f"{mark} {scenario.id:42s} [{model}] r{result.repeat} {result.latency_s:6.1f}s "
                f"in={result.tokens_in:>6} out={result.tokens_out:>5} cache={result.cache_read:>6} "
                f"${result.cost_millicents / 100_000:.5f}"
            )
            for line in result.failure_lines():
                self.stdout.write(self.style.ERROR(f"      - {line}"))
            if writer is not None:
                writer.write_run(scenario.id, scenario.category, model, scenario.fingerprint, list(scenario.tags),
                                 result)

        started = time.monotonic()
        try:
            outcomes = run_all(SCENARIOS, models, only=options["only"], tag=options["tag"], repeats=repeats,
                               record_dir=options["record_dir"] or None, on_run=on_run)
        except ProviderNotConfigured as e:
            raise CommandError(str(e))
        self.stdout.write(f"wall time: {time.monotonic() - started:.0f}s")
        if writer is not None:
            results = writer.finalize(outcomes)
            self.stdout.write(f"results written to {options['out']}")
            return results
        return build_results(meta, outcomes)

    def _reports(self, results: dict, options) -> tuple[dict[str, RegressionReport], list[str]]:
        reports: dict[str, RegressionReport] = {}
        unbaselined: list[str] = []
        if not options["baseline"]:
            return reports, list(results.get("summary", {}))
        thresholds = Thresholds()
        for model in results.get("summary", {}):
            path = baseline_path(options["baseline"], model)
            if not path.exists():
                unbaselined.append(model)
                continue
            try:
                reports[model] = compare(load_results(path), results, model, thresholds,
                                         fail_on_metrics=options["fail_on_metrics"])
            except (IncomparableResults, ValueError) as e:
                raise CommandError(f"{path}: {e}")
        return reports, unbaselined

    def _finish(self, results: dict, options) -> None:
        reports, unbaselined = self._reports(results, options)
        summary = results.get("summary", {})
        self.stdout.write("")
        for model, m in summary.items():
            self.stdout.write(
                f"{model}: {m['passed']}/{m['scenarios']} passed ({m['errored']} errored, mean pass rate "
                f"{m['mean_pass_rate']:.0%}) | cache hit {m['cache_hit_rate']:.0%} | avg latency {m['avg_latency_s']}s | "
                f"${m['cost_millicents'] / 100_000:.4f} total (${m['cost_per_run_millicents'] / 100_000:.5f}/run)"
            )
        for model, report in reports.items():
            counts = report.counts()
            line = ", ".join(f"{k}={v}" for k, v in counts.items() if v)
            style = self.style.ERROR if report.has_gating_failures else self.style.SUCCESS
            self.stdout.write(style(f"{model} vs baseline: {line or 'no scenarios'}"))
            for c in report.by_status("regressed") + report.by_status("errored"):
                self.stdout.write(self.style.ERROR(
                    f"      - {c.status}: {c.scenario_id} {c.rate_label('baseline')} -> {c.rate_label('current')}"
                    + "".join(f" | {ch.id} {ch.baseline}->{ch.current}" for ch in c.check_changes)
                ))
        if options["baseline"] and unbaselined:
            self.stdout.write(self.style.WARNING(f"no baseline for: {', '.join(unbaselined)} (gating on any failure)"))

        markdown = render_markdown(results, reports)
        if options["report"]:
            Path(options["report"]).parent.mkdir(parents=True, exist_ok=True)
            Path(options["report"]).write_text(markdown, encoding="utf-8")
            self.stdout.write(f"report written to {options['report']}")
        step_summary = os.environ.get("GITHUB_STEP_SUMMARY")
        if step_summary:
            with open(step_summary, "a", encoding="utf-8") as fh:
                fh.write(markdown + "\n")

        if options["update_baseline"]:
            self._update_baselines(results, options["baseline"])

        fail_on = options["fail_on"] or ("regression" if options["baseline"] else "any")
        outcomes = outcomes_from_results(results)
        failing: list[str] = []
        for model in summary:
            if fail_on == "regression" and model in reports:
                if reports[model].has_gating_failures:
                    failing.append(f"{model}: regressions/errors vs baseline")
            else:
                bad = [o.scenario_id for o in outcomes if o.model == model and not o.passed]
                if bad:
                    failing.append(f"{model}: {len(bad)} scenario(s) not passing")
        if failing and not options["update_baseline"]:
            raise CommandError("; ".join(failing))
        if failing:
            self.stdout.write(self.style.WARNING("not gating because --update-baseline was given: " + "; ".join(failing)))
            return
        self.stdout.write(self.style.SUCCESS("eval gate passed"))

    def _update_baselines(self, results: dict, directory: str) -> None:
        refused = []
        for model in results.get("summary", {}):
            per_model = results_for_model(results, model)
            errored = [o["scenario_id"] for o in per_model["outcomes"] if o["errored_runs"]]
            if errored:
                refused.append(f"{model} ({len(errored)} errored: {', '.join(errored[:5])})")
                continue
            path = baseline_path(directory, model)
            existing = load_results(path) if path.exists() else None
            merged = merge_results(existing, per_model, keep_ids={s.id for s in SCENARIOS})
            write_json(path, merged)
            self.stdout.write(self.style.SUCCESS(
                f"baseline written: {path} ({len(per_model['outcomes'])} updated, {len(merged['outcomes'])} total)"
            ))
        if refused:
            raise CommandError("refusing to baseline runs with errors: " + "; ".join(refused))
