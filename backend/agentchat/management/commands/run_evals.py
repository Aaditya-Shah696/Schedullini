"""Run the scripted advising eval set against one or more models.

    python manage.py run_evals                                    # selected provider's default model
    python manage.py run_evals --models gemini-3-flash-preview,claude-opus-4-8   # cross-provider compare
    python manage.py run_evals --only redteam                     # one category or id
    python manage.py run_evals --out evals/results.json           # persist for nightly diffing

Each model routes to its provider by id prefix. A model whose provider key
is unset exits non-zero (house rule — evals never pass on a mock). Exit
code is non-zero when any scenario fails.
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from core.exceptions import ProviderNotConfigured
from evals.harness import run_all, summarize
from evals.scenarios import SCENARIOS


class Command(BaseCommand):
    help = "Run the scripted agent eval scenarios against the live provider."

    def add_arguments(self, parser):
        parser.add_argument(
            "--models",
            default="",
            help="Comma-separated model ids to compare (default: settings.AGENT_MODEL).",
        )
        parser.add_argument("--only", default="", help="Run only scenarios whose id or category matches.")
        parser.add_argument("--out", default="", help="Write full JSON results to this path.")
        parser.add_argument("--list", action="store_true", help="List scenarios and exit (no API calls).")

    def handle(self, *args, **options):
        if options["list"]:
            for s in SCENARIOS:
                self.stdout.write(f"{s.id:42s} [{s.category}] {len(s.turns)} turn(s)")
            self.stdout.write(f"\n{len(SCENARIOS)} scenarios total")
            return

        models = [m.strip() for m in options["models"].split(",") if m.strip()]
        if not models:
            from agentchat.providers import get_provider

            models = [settings.AGENT_MODEL or get_provider().default_model]
        # Missing provider key raises ProviderNotConfigured -> CommandError below.
        started = time.monotonic()
        try:
            outcomes = run_all(SCENARIOS, models, only=options["only"])
        except ProviderNotConfigured as e:
            raise CommandError(str(e))
        elapsed = time.monotonic() - started

        if not outcomes:
            raise CommandError(f"--only {options['only']!r} matched no scenarios")

        failed = [o for o in outcomes if not o.passed]
        for o in outcomes:
            mark = self.style.SUCCESS("PASS") if o.passed else self.style.ERROR("FAIL")
            self.stdout.write(
                f"{mark} {o.scenario_id:42s} [{o.model}] "
                f"{o.latency_s:6.1f}s  in={o.tokens_in:>6} out={o.tokens_out:>5} "
                f"cache={o.cache_read:>6} ${o.cost_millicents / 100_000:.5f}"
            )
            for f in o.failures:
                self.stdout.write(self.style.ERROR(f"      - {f}"))

        self.stdout.write("")
        summary = summarize(outcomes)
        for model, m in summary.items():
            self.stdout.write(
                f"{model}: {m['passed']}/{m['scenarios']} passed | "
                f"cache hit {m['cache_hit_rate']:.0%} | avg latency {m['avg_latency_s']}s | "
                f"${m['cost_millicents'] / 100_000:.4f} total (${m['cost_per_scenario_millicents'] / 100_000:.5f}/scenario)"
            )
        self.stdout.write(f"wall time: {elapsed:.0f}s")

        if options["out"]:
            payload = {
                "ran_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "models": models,
                "outcomes": [asdict(o) for o in outcomes],
                "summary": summary,
            }
            with open(options["out"], "w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=2)
            self.stdout.write(f"results written to {options['out']}")

        if failed:
            raise CommandError(f"{len(failed)} scenario run(s) failed")
        self.stdout.write(self.style.SUCCESS("all scenarios passed"))
