from __future__ import annotations

import hashlib
import json
import re
import statistics
import subprocess
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

SCHEMA_VERSION = 2

RUN_STATUSES = ("passed", "failed", "errored")
METRIC_KEYS = ("tokens_in", "tokens_out", "cache_read", "cache_write", "cost_millicents", "latency_s", "iterations")


@dataclass
class CheckResult:
    id: str
    kind: str
    passed: bool
    detail: str = ""

    @classmethod
    def from_dict(cls, d: dict) -> CheckResult:
        return cls(id=d["id"], kind=d.get("kind", ""), passed=bool(d["passed"]), detail=d.get("detail", ""))


@dataclass
class RunResult:
    repeat: int
    status: str
    failures: list[str] = field(default_factory=list)
    checks: list[CheckResult] = field(default_factory=list)
    error: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    cache_read: int = 0
    cache_write: int = 0
    cost_millicents: float = 0.0
    latency_s: float = 0.0
    iterations: int = 0
    turns_run: int = 0

    def __post_init__(self):
        if self.status not in RUN_STATUSES:
            raise ValueError(f"unknown run status {self.status!r}")

    @property
    def passed(self) -> bool:
        return self.status == "passed"

    def failure_lines(self) -> list[str]:
        lines = list(self.failures)
        lines += [f"{c.id}: {c.detail}" for c in self.checks if not c.passed]
        if self.error:
            lines.append(self.error)
        return lines

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> RunResult:
        data = dict(d)
        data["checks"] = [CheckResult.from_dict(c) for c in d.get("checks", [])]
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in data.items() if k in known})


def safe_model_name(model: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", model)


def _median(values: list[float]) -> float:
    return float(statistics.median(values)) if values else 0.0


@dataclass
class ScenarioOutcome:
    scenario_id: str
    category: str
    model: str
    fingerprint: str
    tags: list[str] = field(default_factory=list)
    runs: list[RunResult] = field(default_factory=list)

    @property
    def run_count(self) -> int:
        return len(self.runs)

    @property
    def passed_runs(self) -> int:
        return sum(1 for r in self.runs if r.passed)

    @property
    def errored_runs(self) -> int:
        return sum(1 for r in self.runs if r.status == "errored")

    @property
    def pass_rate(self) -> float:
        return self.passed_runs / self.run_count if self.runs else 0.0

    @property
    def passed(self) -> bool:
        return bool(self.runs) and self.passed_runs == self.run_count

    @property
    def errored(self) -> bool:
        return self.errored_runs > 0

    def check_rates(self) -> dict[str, dict[str, int]]:
        rates: dict[str, dict[str, int]] = {}
        for run in self.runs:
            for c in run.checks:
                entry = rates.setdefault(c.id, {"passed": 0, "total": 0})
                entry["total"] += 1
                entry["passed"] += 1 if c.passed else 0
        return rates

    def medians(self) -> dict[str, float]:
        return {k: round(_median([float(getattr(r, k)) for r in self.runs]), 3) for k in METRIC_KEYS}

    def totals(self) -> dict[str, float]:
        return {k: round(sum(float(getattr(r, k)) for r in self.runs), 3) for k in METRIC_KEYS}

    def failure_lines(self) -> list[str]:
        seen: list[str] = []
        for run in self.runs:
            for line in run.failure_lines():
                if line not in seen:
                    seen.append(line)
        return seen

    def to_dict(self) -> dict:
        return {
            "scenario_id": self.scenario_id,
            "category": self.category,
            "model": self.model,
            "fingerprint": self.fingerprint,
            "tags": list(self.tags),
            "pass_rate": round(self.pass_rate, 4),
            "passed": self.passed,
            "passed_runs": self.passed_runs,
            "errored_runs": self.errored_runs,
            "run_count": self.run_count,
            "check_rates": self.check_rates(),
            "medians": self.medians(),
            "totals": self.totals(),
            "runs": [r.to_dict() for r in self.runs],
        }

    @classmethod
    def from_dict(cls, d: dict) -> ScenarioOutcome:
        return cls(
            scenario_id=d["scenario_id"],
            category=d.get("category", ""),
            model=d["model"],
            fingerprint=d.get("fingerprint", ""),
            tags=list(d.get("tags", [])),
            runs=[RunResult.from_dict(r) for r in d.get("runs", [])],
        )


def summarize(outcomes: list[ScenarioOutcome]) -> dict[str, dict]:
    by_model: dict[str, dict] = {}
    for o in outcomes:
        m = by_model.setdefault(
            o.model,
            {
                "scenarios": 0, "runs": 0, "passed": 0, "failed": 0, "errored": 0, "pass_rate_sum": 0.0,
                "cost_millicents": 0.0, "tokens_in": 0, "tokens_out": 0, "cache_read": 0, "cache_write": 0,
                "median_latency_sum": 0.0,
            },
        )
        totals = o.totals()
        m["scenarios"] += 1
        m["runs"] += o.run_count
        if o.errored:
            m["errored"] += 1
        elif o.passed:
            m["passed"] += 1
        else:
            m["failed"] += 1
        m["pass_rate_sum"] += o.pass_rate
        m["cost_millicents"] += totals["cost_millicents"]
        for k in ("tokens_in", "tokens_out", "cache_read", "cache_write"):
            m[k] += int(totals[k])
        m["median_latency_sum"] += o.medians()["latency_s"]
    for m in by_model.values():
        scenarios = max(m["scenarios"], 1)
        prompt_tokens = m["tokens_in"] + m["cache_read"] + m["cache_write"]
        m["mean_pass_rate"] = round(m.pop("pass_rate_sum") / scenarios, 4)
        m["cache_hit_rate"] = round(m["cache_read"] / prompt_tokens, 4) if prompt_tokens else 0.0
        m["avg_latency_s"] = round(m.pop("median_latency_sum") / scenarios, 2)
        m["cost_per_run_millicents"] = round(m["cost_millicents"] / max(m["runs"], 1), 2)
        m["cost_millicents"] = round(m["cost_millicents"], 2)
    return by_model


def cache_hit_rate(cache_read: float, tokens_in: float, cache_write: float) -> float:
    total = cache_read + tokens_in + cache_write
    return cache_read / total if total else 0.0


def scenario_fingerprint(scenario) -> str:
    payload = {
        "turns": list(scenario.turns),
        "setup_board": scenario.setup_board,
        "completed": [list(c) for c in scenario.completed],
        "profile": scenario.profile,
        "between_turns": {str(k): v for k, v in sorted(scenario.between_turns.items())},
        "seed_transcripts": scenario.seed_transcripts,
        "seed_daily_usage": scenario.seed_daily_usage,
        "major_slug": scenario.major_slug,
        "allow_turn_errors": scenario.allow_turn_errors,
        "checks": [c.id for c in scenario.checks],
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def prompt_sha256() -> str:
    from agentchat.prompts import SYSTEM_PROMPT

    return _sha256(SYSTEM_PROMPT)


def tools_sha256() -> str:
    from agentchat.tools import ALL_TOOLS

    schema = [{"name": t.name, "description": t.description, "input_schema": t.input_schema} for t in ALL_TOOLS]
    return _sha256(json.dumps(schema, sort_keys=True))


def _git(*args: str) -> str:
    try:
        out = subprocess.run(["git", *args], capture_output=True, text=True, timeout=10, check=True)
    except (OSError, subprocess.SubprocessError):
        return ""
    return out.stdout.strip()


def run_metadata(models: list[str], repeats: dict[str, int], only: str = "", tag: str = "",
                 scenario_count: int = 0) -> dict:
    from agentchat.providers import infer_provider

    sha = _git("rev-parse", "HEAD") or "unknown"
    dirty = bool(_git("status", "--porcelain")) if sha != "unknown" else False
    return {
        "schema_version": SCHEMA_VERSION,
        "ran_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "git_sha": sha,
        "git_dirty": dirty,
        "prompt_sha256": prompt_sha256(),
        "tools_sha256": tools_sha256(),
        "models": list(models),
        "providers": {m: infer_provider(m) for m in models},
        "repeats": dict(repeats),
        "only": only,
        "tag": tag,
        "scenario_count": scenario_count,
    }


def build_results(meta: dict, outcomes: list[ScenarioOutcome]) -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "meta": meta,
        "outcomes": [o.to_dict() for o in outcomes],
        "summary": summarize(outcomes),
    }


def outcomes_from_results(results: dict) -> list[ScenarioOutcome]:
    return [ScenarioOutcome.from_dict(o) for o in results.get("outcomes", [])]


def results_for_model(results: dict, model: str) -> dict:
    outcomes = [o for o in outcomes_from_results(results) if o.model == model]
    meta = dict(results.get("meta", {}))
    meta["models"] = [model]
    out = build_results(meta, outcomes)
    out["model"] = model
    return out


def merge_results(existing: dict | None, update: dict, keep_ids: set[str]) -> dict:
    merged: dict[str, ScenarioOutcome] = {}
    if existing:
        for o in outcomes_from_results(existing):
            if o.scenario_id in keep_ids:
                merged[o.scenario_id] = o
    for o in outcomes_from_results(update):
        merged[o.scenario_id] = o
    ordered = [merged[i] for i in sorted(merged)]
    out = build_results(update.get("meta", {}), ordered)
    if "model" in update:
        out["model"] = update["model"]
    return out


def load_results(path: str | Path) -> dict:
    path = Path(path)
    if path.suffix == ".jsonl":
        return recover_from_jsonl(path)
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    version = data.get("schema_version")
    if version != SCHEMA_VERSION:
        raise ValueError(f"{path}: results schema_version {version!r}, expected {SCHEMA_VERSION}")
    return data


def write_json(path: str | Path, data: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(data, fh, indent=2, sort_keys=False)
        fh.write("\n")
    tmp.replace(path)


def jsonl_path_for(path: str | Path) -> Path:
    path = Path(path)
    return path.with_name(path.stem + ".jsonl")


class ResultsWriter:
    def __init__(self, path: str | Path, meta: dict):
        self.path = Path(path)
        self.jsonl = jsonl_path_for(self.path)
        self.jsonl.parent.mkdir(parents=True, exist_ok=True)
        self.meta = meta
        with open(self.jsonl, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps({"type": "meta", "meta": meta}) + "\n")

    def write_run(self, scenario_id: str, category: str, model: str, fingerprint: str, tags: list[str],
                  run: RunResult) -> None:
        line = {
            "type": "run", "scenario_id": scenario_id, "category": category, "model": model,
            "fingerprint": fingerprint, "tags": list(tags), "run": run.to_dict(),
        }
        with open(self.jsonl, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(line) + "\n")
            fh.flush()

    def finalize(self, outcomes: list[ScenarioOutcome]) -> dict:
        results = build_results(self.meta, outcomes)
        write_json(self.path, results)
        return results


def recover_from_jsonl(path: str | Path) -> dict:
    meta: dict = {}
    outcomes: dict[tuple[str, str], ScenarioOutcome] = {}
    with open(path, encoding="utf-8") as fh:
        for raw in fh:
            raw = raw.strip()
            if not raw:
                continue
            try:
                line = json.loads(raw)
            except json.JSONDecodeError:
                break
            if line.get("type") == "meta":
                meta = line["meta"]
            elif line.get("type") == "run":
                key = (line["model"], line["scenario_id"])
                outcome = outcomes.get(key)
                if outcome is None:
                    outcome = ScenarioOutcome(
                        scenario_id=line["scenario_id"], category=line.get("category", ""), model=line["model"],
                        fingerprint=line.get("fingerprint", ""), tags=list(line.get("tags", [])),
                    )
                    outcomes[key] = outcome
                outcome.runs.append(RunResult.from_dict(line["run"]))
    return build_results(meta, list(outcomes.values()))
