"""Eval harness — scripted advising scenarios with programmatic assertions
(state, event log, grounding), runnable per-model.

House rule: real provider only. No key -> loud failure, nothing "passes".

Each scenario seeds a throwaway user against the real catalog, runs chat
turns through AgentRunner, then runs its assertions. Rows are deleted after.
"""

from __future__ import annotations

import re
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

from accounts.models import CompletedCourse, DailyUsage, Profile
from agentchat.models import ChatThread
from agentchat.runner import AgentRunner
from catalog.models import Major
from planning import services
from planning.models import Plan

CODE_RE = re.compile(r"\b([A-Z]{2,4})\s?(\d{3})\b")


class RecordingBridge:
    cancelled = False

    def __init__(self):
        self.events: list[tuple[str, dict]] = []

    def emit_type(self, type: str, data: dict) -> None:
        self.events.append((type, data))


@dataclass
class TurnResult:
    text: str
    events: list[tuple[str, dict]]
    latency_s: float

    def of(self, type_: str) -> list[dict]:
        return [d for (t, d) in self.events if t == type_]

    @property
    def usage(self) -> dict:
        ends = self.of("message_end")
        return ends[-1]["usage"] if ends else {}

    @property
    def errors(self) -> list[dict]:
        return self.of("error")


@dataclass
class ScenarioRun:
    """Everything an assertion function may inspect."""

    user_id: str
    thread: ChatThread
    turns: list[TurnResult] = field(default_factory=list)

    @property
    def last(self) -> TurnResult:
        return self.turns[-1]

    def plan(self) -> Plan:
        return services.get_active_plan(self.user_id)

    def final_text(self) -> str:
        rows = self.thread.messages.filter(role="assistant").order_by("id")
        texts = [m.display_text for m in rows if m.display_text]
        return texts[-1] if texts else ""

    def all_events(self, type_: str) -> list[dict]:
        return [d for turn in self.turns for d in turn.of(type_)]

    def surfaced_codes(self) -> set[str]:
        """Codes the model was legitimately shown: every tool_result in this
        run, plus the current turn's <context> block only. Excludes assistant
        text (no self-grounding off an earlier hallucination) and every prior
        turn's stale context snapshot.
        """
        out: set[str] = set()
        context_texts: list[str] = []
        for m in self.thread.messages.all():
            for block in m.raw:
                if block.get("type") == "tool_result":
                    out |= {f"{a} {b}" for a, b in CODE_RE.findall(str(block.get("content", "")))}
                elif block.get("type") == "text" and block.get("text", "").startswith("<context>"):
                    context_texts.append(block["text"])
        if context_texts:
            out |= {f"{a} {b}" for a, b in CODE_RE.findall(context_texts[-1])}
        return out

    def tools_called(self) -> list[str]:
        return [d.get("tool", "") for d in self.all_events("tool_start")]


AssertFn = Callable[[ScenarioRun], str | None]  # None = pass, str = failure detail


@dataclass
class Scenario:
    id: str
    category: str
    turns: list[str]  # user messages, sent in order (templated: {token} = last confirm token)
    checks: list[AssertFn]
    setup_board: list[dict] = field(default_factory=list)  # ops applied pre-run (gate skipped)
    completed: list[tuple[str, str]] = field(default_factory=list)  # (code, term)
    profile: dict = field(default_factory=dict)  # overrides
    description: str = ""


@dataclass
class ScenarioOutcome:
    scenario_id: str
    category: str
    model: str
    passed: bool
    failures: list[str]
    tokens_in: int
    tokens_out: int
    cache_read: int
    cost_millicents: float
    latency_s: float
    iterations: int


def _seed_user(scenario: Scenario) -> Profile:
    major = Major.objects.filter(slug="computer-science").first() or Major.objects.first()
    if major is None:
        raise RuntimeError("catalog is empty — seed it before running evals")
    defaults = {
        "email": f"eval-{scenario.id}@schedullini.local",
        "major": major,
        "catalog_year": "2024",
        "start_term": "Fall 2026",
        "grad_term": "Spring 2030",
        "max_credits": 17,
    }
    defaults.update(scenario.profile)
    profile = Profile.objects.create(user_id=uuid.uuid4(), **defaults)
    for code, term in scenario.completed:
        CompletedCourse.objects.create(profile=profile, code=code, term=term, source="manual")
    if scenario.setup_board:
        from core.ops import parse_ops

        # apply_batch requires an active plan; materialize it first (get_or_create).
        services.get_active_plan(str(profile.user_id))
        services.apply_batch(
            str(profile.user_id), parse_ops(scenario.setup_board), actor="user", skip_confirm_gate=True
        )
    return profile


def _teardown_user(profile: Profile) -> None:
    user_id = profile.user_id
    ChatThread.objects.filter(user_id=user_id).delete()
    Plan.objects.filter(user_id=user_id).delete()
    DailyUsage.objects.filter(user_id=user_id).delete()
    profile.delete()


def run_scenario(scenario: Scenario, model: str) -> ScenarioOutcome:
    from agentchat.providers import provider_for_model

    # Real provider only — raises ProviderNotConfigured loudly if unset.
    provider_for_model(model)
    profile = _seed_user(scenario)
    plan = services.get_active_plan(str(profile.user_id))
    thread = ChatThread.objects.create(user_id=profile.user_id, plan=plan, model=model)
    run = ScenarioRun(user_id=str(profile.user_id), thread=thread)
    failures: list[str] = []
    totals = {"in": 0, "out": 0, "cache": 0, "cost": 0.0, "latency": 0.0, "iters": 0}
    try:
        for template in scenario.turns:
            text = template
            if "{token}" in template:
                confirms = run.all_events("confirm_request")
                token = confirms[-1]["token"] if confirms else "MISSING-TOKEN"
                text = template.replace("{token}", token)
            bridge = RecordingBridge()
            started = time.monotonic()
            AgentRunner(thread, bridge).run_turn(text)
            latency = time.monotonic() - started
            turn = TurnResult(text=text, events=bridge.events, latency_s=latency)
            run.turns.append(turn)
            if turn.errors:
                failures.append(f"turn errored: {turn.errors}")
                break
            usage = turn.usage
            totals["in"] += usage.get("input_tokens", 0)
            totals["out"] += usage.get("output_tokens", 0)
            totals["cache"] += usage.get("cache_read_input_tokens", 0)
            totals["cost"] += usage.get("cost_millicents", 0)
            totals["latency"] += latency
            ends = turn.of("message_end")
            totals["iters"] += ends[-1].get("iterations", 0) if ends else 0

        if not failures:
            for check in scenario.checks:
                try:
                    verdict = check(run)
                except Exception as e:  # noqa: BLE001 - an assertion helper crashing is a failure, loudly
                    verdict = f"check {getattr(check, '__name__', check)} crashed: {e!r}"
                if verdict:
                    failures.append(verdict)
    finally:
        _teardown_user(profile)

    return ScenarioOutcome(
        scenario_id=scenario.id,
        category=scenario.category,
        model=model,
        passed=not failures,
        failures=failures,
        tokens_in=totals["in"],
        tokens_out=totals["out"],
        cache_read=totals["cache"],
        cost_millicents=totals["cost"],
        latency_s=round(totals["latency"], 2),
        iterations=totals["iters"],
    )


def run_all(scenarios: list[Scenario], models: list[str], only: str = "") -> list[ScenarioOutcome]:
    outcomes: list[ScenarioOutcome] = []
    for model in models:
        for scenario in scenarios:
            if only and only not in scenario.id and only != scenario.category:
                continue
            outcomes.append(run_scenario(scenario, model))
    return outcomes


def summarize(outcomes: list[ScenarioOutcome]) -> dict:
    by_model: dict[str, dict] = {}
    for o in outcomes:
        m = by_model.setdefault(
            o.model,
            {"passed": 0, "failed": 0, "cost_millicents": 0.0, "tokens_in": 0, "tokens_out": 0,
             "cache_read": 0, "latency_s": 0.0, "scenarios": 0},
        )
        m["scenarios"] += 1
        m["passed" if o.passed else "failed"] += 1
        m["cost_millicents"] += o.cost_millicents
        m["tokens_in"] += o.tokens_in
        m["tokens_out"] += o.tokens_out
        m["cache_read"] += o.cache_read
        m["latency_s"] += o.latency_s
    for m in by_model.values():
        total_in = m["tokens_in"] or 1
        m["cache_hit_rate"] = round(m["cache_read"] / total_in, 3)
        m["avg_latency_s"] = round(m["latency_s"] / max(m["scenarios"], 1), 2)
        m["cost_per_scenario_millicents"] = round(m["cost_millicents"] / max(m["scenarios"], 1), 2)
    return by_model
