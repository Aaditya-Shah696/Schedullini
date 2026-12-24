from __future__ import annotations

from evals.results import (
    SCHEMA_VERSION,
    CheckResult,
    RunResult,
    ScenarioOutcome,
    build_results,
)

META = {
    "schema_version": SCHEMA_VERSION,
    "ran_at": "2026-10-12T00:00:00Z",
    "git_sha": "a" * 40,
    "git_dirty": False,
    "prompt_sha256": "p" * 64,
    "tools_sha256": "t" * 64,
    "repeats": {"m": 3},
    "only": "",
    "tag": "",
}


def run(status: str = "passed", checks: dict[str, bool] | None = None, cost: float = 100.0, latency: float = 5.0,
        tokens_in: int = 4000, tokens_out: int = 500, cache_read: int = 0, cache_write: int = 0,
        repeat: int = 0, failures: list[str] | None = None, error: str = "") -> RunResult:
    return RunResult(
        repeat=repeat,
        status=status,
        failures=failures or [],
        checks=[CheckResult(cid, "state", ok, "" if ok else f"{cid} failed") for cid, ok in (checks or {}).items()],
        error=error,
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        cache_read=cache_read,
        cache_write=cache_write,
        cost_millicents=cost,
        latency_s=latency,
        iterations=2,
        turns_run=1,
    )


def outcome(scenario_id: str, statuses: list[str], model: str = "m", fingerprint: str | None = None,
            category: str = "read", check_id: str = "grounded", **run_kwargs) -> ScenarioOutcome:
    runs = []
    for i, status in enumerate(statuses):
        checks = {check_id: status == "passed"} if status != "errored" else {}
        runs.append(run(status=status, checks=checks, repeat=i, **run_kwargs))
    return ScenarioOutcome(
        scenario_id=scenario_id, category=category, model=model,
        fingerprint=fingerprint or f"fp-{scenario_id}", runs=runs,
    )


def results(*outcomes: ScenarioOutcome, meta: dict | None = None, model: str | None = None) -> dict:
    data = build_results({**META, **(meta or {}), "models": sorted({o.model for o in outcomes})}, list(outcomes))
    if model:
        data["model"] = model
    return data
