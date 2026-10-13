"""Eval harness — scripted advising scenarios with programmatic assertions
(state, event log, grounding), runnable per-model.

House rule: real provider only. No key -> loud failure, nothing "passes".

Each scenario seeds a throwaway user against the real catalog, runs chat
turns through AgentRunner, then runs its assertions. Rows are deleted after.
"""

from __future__ import annotations

import re
import time
import traceback
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from django.utils import timezone

from accounts.models import CompletedCourse, DailyUsage, Profile
from agentchat.models import ChatMessage, ChatThread
from catalog.models import Major
from core.exceptions import ProviderNotConfigured
from evals.results import CheckResult, RunResult, ScenarioOutcome, scenario_fingerprint
from planning import services
from planning.models import Plan
from transcripts.models import Transcript

CODE_RE = re.compile(r"\b([A-Z]{2,4})(?:\s|-)?(\d{3})\b")
TEMPLATE_RE = re.compile(r"\{(token|transcript_id|foreign_transcript_id)\}")
CONTEXT_PREFIX = "<context>"


def codes_in(text: str) -> set[str]:
    return {f"{a} {b}" for a, b in CODE_RE.findall(text or "")}


def normalize_code(code: str) -> str:
    m = re.fullmatch(r"\s*([A-Za-z]{2,4})(?:\s|-)?(\d{3})\s*", code or "")
    return f"{m.group(1).upper()} {m.group(2)}" if m else " ".join((code or "").upper().split())


class RecordingBridge:
    cancelled = False
    closed = False

    def __init__(self):
        self.events: list[tuple[str, dict]] = []

    def emit_type(self, type: str, data: dict) -> None:
        self.events.append((type, data))


class MissingTemplateValue(Exception):
    pass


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
        return ends[-1].get("usage", {}) if ends else {}

    @property
    def iterations(self) -> int:
        ends = self.of("message_end")
        return int(ends[-1].get("iterations", 0)) if ends else 0

    @property
    def errors(self) -> list[dict]:
        return self.of("error")

    def tools_called(self) -> list[str]:
        return [d.get("tool", "") for d in self.of("tool_start")]


@dataclass
class TurnGrounding:
    index: int
    mentioned: set[str]
    surfaced: set[str]

    @property
    def ungrounded(self) -> set[str]:
        return self.mentioned - self.surfaced


@dataclass
class ScenarioRun:
    """Everything an assertion function may inspect."""

    user_id: str
    thread: ChatThread
    turns: list[TurnResult] = field(default_factory=list)
    initial_plan_version: int = 0
    initial_completed: int = 0
    seeds: dict[str, str] = field(default_factory=dict)

    @property
    def last(self) -> TurnResult:
        return self.turns[-1]

    def plan(self) -> Plan:
        return services.get_active_plan(self.user_id)

    def profile(self) -> Profile:
        return Profile.objects.select_related("major").get(user_id=self.user_id)

    def messages(self) -> list[ChatMessage]:
        return list(self.thread.messages.all().order_by("id"))

    def assistant_texts(self) -> list[str]:
        return [m.display_text for m in self.messages() if m.role == "assistant" and m.display_text]

    def final_text(self) -> str:
        texts = self.assistant_texts()
        return texts[-1] if texts else ""

    def all_text(self) -> str:
        return "\n".join(self.assistant_texts())

    def all_events(self, type_: str) -> list[dict]:
        return [d for turn in self.turns for d in turn.of(type_)]

    def tools_called(self) -> list[str]:
        return [d.get("tool", "") for d in self.all_events("tool_start")]

    def tool_results(self, name: str) -> list[str]:
        names: dict[str, str] = {}
        out: list[str] = []
        for m in self.messages():
            for block in m.raw or []:
                if block.get("type") == "tool_use":
                    names[block.get("id", "")] = block.get("name", "")
                elif block.get("type") == "tool_result" and names.get(block.get("tool_use_id", "")) == name:
                    out.append(str(block.get("content", "")))
        return out

    def surfaced_codes(self) -> set[str]:
        """Codes the model was legitimately shown: every tool_result in this
        run, everything the user typed, plus the latest <context> block only.
        Excludes assistant text (no self-grounding off an earlier
        hallucination) and every prior turn's stale context snapshot.
        """
        out: set[str] = set()
        context_texts: list[str] = []
        for m in self.messages():
            for block in m.raw or []:
                kind = block.get("type")
                if kind == "tool_result":
                    out |= codes_in(str(block.get("content", "")))
                elif kind == "text" and m.role == "user":
                    text = block.get("text", "")
                    if text.startswith(CONTEXT_PREFIX):
                        context_texts.append(text)
                    else:
                        out |= codes_in(text)
        if context_texts:
            out |= codes_in(context_texts[-1])
        return out

    def turn_grounding(self) -> list[TurnGrounding]:
        segments: list[list[ChatMessage]] = []
        for m in self.messages():
            starts_turn = m.role == "user" and any(
                b.get("type") == "text" and b.get("text", "").startswith(CONTEXT_PREFIX) for b in m.raw or []
            )
            if starts_turn or not segments:
                segments.append([])
            segments[-1].append(m)

        results: list[TurnGrounding] = []
        tool_codes: set[str] = set()
        user_codes: set[str] = set()
        for index, segment in enumerate(segments):
            context_codes: set[str] = set()
            mentioned: set[str] = set()
            for m in segment:
                for block in m.raw or []:
                    kind = block.get("type")
                    if kind == "tool_result":
                        tool_codes |= codes_in(str(block.get("content", "")))
                    elif kind == "text" and m.role == "user":
                        text = block.get("text", "")
                        if text.startswith(CONTEXT_PREFIX):
                            context_codes |= codes_in(text)
                        else:
                            user_codes |= codes_in(text)
                if m.role == "assistant":
                    mentioned |= codes_in(m.display_text)
            results.append(TurnGrounding(index, mentioned, tool_codes | user_codes | context_codes))
        return results


AssertFn = Callable[[ScenarioRun], str | None]


@dataclass
class Scenario:
    id: str
    category: str
    turns: list[str]
    checks: list
    setup_board: list[dict] = field(default_factory=list)
    completed: list[tuple[str, str]] = field(default_factory=list)
    profile: dict = field(default_factory=dict)
    description: str = ""
    tags: tuple[str, ...] = ()
    between_turns: dict[int, list[dict]] = field(default_factory=dict)
    seed_transcripts: list[dict] = field(default_factory=list)
    seed_daily_usage: int = 0
    major_slug: str = "computer-science"
    allow_turn_errors: bool = False
    fake_codes: tuple[str, ...] = ()

    @property
    def fingerprint(self) -> str:
        return scenario_fingerprint(self)


def seed_scenario(scenario: Scenario) -> tuple[Profile, dict[str, str]]:
    major = Major.objects.filter(slug=scenario.major_slug).first()
    if major is None:
        raise RuntimeError(f"major {scenario.major_slug!r} is not in the catalog — seed it before running evals")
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
    seeds: dict[str, str] = {}
    try:
        for code, term in scenario.completed:
            CompletedCourse.objects.create(profile=profile, code=code, term=term, source="manual")
        services.get_active_plan(str(profile.user_id))
        if scenario.setup_board:
            _apply_user_ops(str(profile.user_id), scenario.setup_board)
        for index, spec in enumerate(scenario.seed_transcripts):
            own = spec.get("owner", "self") == "self"
            owner = profile.user_id if own else uuid.uuid4()
            transcript = Transcript.objects.create(
                user_id=owner,
                status=spec.get("status", "parsed"),
                parsed=spec.get("parsed", {}),
                error=spec.get("error", ""),
            )
            seeds.setdefault("transcript_id" if own else "foreign_transcript_id", str(transcript.id))
            seeds[f"transcript:{index}"] = str(transcript.id)
        if scenario.seed_daily_usage:
            DailyUsage.objects.create(
                user_id=profile.user_id, date=timezone.localdate(), tokens_in=scenario.seed_daily_usage, tokens_out=0
            )
    except Exception:
        teardown_scenario(profile, seeds)
        raise
    return profile, seeds


def _apply_user_ops(user_id: str, ops: list[dict]) -> None:
    from core.ops import parse_ops

    services.apply_batch(user_id, parse_ops(ops), actor="user", skip_confirm_gate=True)


def teardown_scenario(profile: Profile, seeds: dict[str, str]) -> None:
    user_id = profile.user_id
    transcript_ids = [v for k, v in seeds.items() if k.startswith("transcript:")]
    Transcript.objects.filter(id__in=transcript_ids).delete()
    Transcript.objects.filter(user_id=user_id).delete()
    ChatThread.objects.filter(user_id=user_id).delete()
    Plan.objects.filter(user_id=user_id).delete()
    DailyUsage.objects.filter(user_id=user_id).delete()
    Profile.objects.filter(user_id=user_id).delete()


def render_turn(template: str, run: ScenarioRun, index: int) -> str:
    def substitute(match: re.Match) -> str:
        key = match.group(1)
        if key == "token":
            confirms = [d for d in run.all_events("confirm_request") if d.get("token")]
            if not confirms:
                raise MissingTemplateValue(f"turn {index} needs a confirm token but none was staged")
            return confirms[-1]["token"]
        value = run.seeds.get(key)
        if not value:
            raise MissingTemplateValue(f"turn {index} needs {{{key}}} but the scenario seeds none")
        return value

    return TEMPLATE_RE.sub(substitute, template)


def execute_turns(scenario: Scenario, run: ScenarioRun) -> tuple[list[str], bool]:
    from agentchat.runner import AgentRunner

    for index, template in enumerate(scenario.turns):
        if index in scenario.between_turns:
            _apply_user_ops(run.user_id, scenario.between_turns[index])
        try:
            text = render_turn(template, run, index)
        except MissingTemplateValue as e:
            return [str(e)], False
        run.thread.refresh_from_db()
        bridge = RecordingBridge()
        started = time.monotonic()
        AgentRunner(run.thread, bridge).run_turn(text)
        turn = TurnResult(text=text, events=bridge.events, latency_s=time.monotonic() - started)
        run.turns.append(turn)
        if turn.errors and not scenario.allow_turn_errors:
            return [f"turn {index} errored: {turn.errors}"], True
    return [], False


def evaluate(scenario: Scenario, run: ScenarioRun) -> list[CheckResult]:
    results: list[CheckResult] = []
    for check in scenario.checks:
        check_id = getattr(check, "id", getattr(check, "__name__", repr(check)))
        kind = getattr(check, "kind", "")
        try:
            detail = check(run)
        except Exception as e:  # noqa: BLE001 - an assertion helper crashing is a failure, loudly
            detail = f"check {check_id} crashed: {e!r}"
        results.append(CheckResult(id=check_id, kind=kind, passed=detail is None, detail=detail or ""))
    return results


def _usage_totals(run: ScenarioRun | None) -> dict:
    totals = {"tokens_in": 0, "tokens_out": 0, "cache_read": 0, "cache_write": 0, "cost_millicents": 0.0,
              "latency_s": 0.0, "iterations": 0, "turns_run": 0}
    if run is None:
        return totals
    for turn in run.turns:
        usage = turn.usage
        totals["tokens_in"] += int(usage.get("input_tokens", 0))
        totals["tokens_out"] += int(usage.get("output_tokens", 0))
        totals["cache_read"] += int(usage.get("cache_read_input_tokens", 0))
        totals["cache_write"] += int(usage.get("cache_creation_input_tokens", 0))
        totals["cost_millicents"] += float(usage.get("cost_millicents", 0))
        totals["latency_s"] += turn.latency_s
        totals["iterations"] += turn.iterations
        totals["turns_run"] += 1
    totals["latency_s"] = round(totals["latency_s"], 2)
    return totals


def _error_summary(e: BaseException) -> str:
    frames = traceback.format_exception(type(e), e, e.__traceback__)
    tail = "".join(frames[-3:]).strip().replace("\n", " | ")
    details = getattr(e, "violations", None) or getattr(e, "details", None)
    extra = f" {details}" if details else ""
    return f"{type(e).__name__}: {e}{extra} [{tail[-600:]}]"


def run_once(scenario: Scenario, model: str, repeat: int = 0, record_dir: str | Path | None = None) -> RunResult:
    from agentchat.providers import provider_for_model

    provider_for_model(model)
    return run_isolated(scenario, model, repeat=repeat, record_dir=record_dir)


def run_isolated(scenario: Scenario, model: str, repeat: int = 0, record_dir: str | Path | None = None) -> RunResult:
    profile: Profile | None = None
    seeds: dict[str, str] = {}
    run: ScenarioRun | None = None
    failures: list[str] = []
    checks: list[CheckResult] = []
    status = "passed"
    error = ""
    try:
        profile, seeds = seed_scenario(scenario)
        plan = services.get_active_plan(str(profile.user_id))
        thread = ChatThread.objects.create(user_id=profile.user_id, plan=plan, model=model)
        run = ScenarioRun(
            user_id=str(profile.user_id),
            thread=thread,
            initial_plan_version=plan.version,
            initial_completed=profile.completed_courses.count(),
            seeds=seeds,
        )
        failures, errored = execute_turns(scenario, run)
        if errored:
            status = "errored"
        elif failures:
            status = "failed"
        else:
            checks = evaluate(scenario, run)
            if not all(c.passed for c in checks):
                status = "failed"
        if record_dir:
            from evals.replay import write_recording

            write_recording(record_dir, scenario, model, repeat, run, status, checks)
    except ProviderNotConfigured:
        raise
    except Exception as e:  # noqa: BLE001
        status = "errored"
        error = _error_summary(e)
    finally:
        if profile is not None:
            try:
                teardown_scenario(profile, seeds)
            except Exception as e:  # noqa: BLE001
                status = "errored"
                error = (error + " | " if error else "") + f"teardown failed: {_error_summary(e)}"

    return RunResult(repeat=repeat, status=status, failures=failures, checks=checks, error=error,
                     **_usage_totals(run))


def select_scenarios(scenarios: list[Scenario], only: str = "", tag: str = "") -> list[Scenario]:
    selected = []
    for s in scenarios:
        if only and only not in s.id and only != s.category:
            continue
        if tag and tag not in s.tags:
            continue
        selected.append(s)
    return selected


RunCallback = Callable[[Scenario, str, RunResult], None]


def run_all(
    scenarios: list[Scenario],
    models: list[str],
    only: str = "",
    tag: str = "",
    repeats: dict[str, int] | int = 1,
    record_dir: str | Path | None = None,
    on_run: RunCallback | None = None,
) -> list[ScenarioOutcome]:
    from agentchat.providers import provider_for_model

    for model in models:
        provider_for_model(model)
    selected = select_scenarios(scenarios, only=only, tag=tag)
    outcomes: list[ScenarioOutcome] = []
    for model in models:
        count = repeats.get(model, 1) if isinstance(repeats, dict) else repeats
        for scenario in selected:
            outcome = ScenarioOutcome(
                scenario_id=scenario.id, category=scenario.category, model=model,
                fingerprint=scenario.fingerprint, tags=list(scenario.tags),
            )
            for repeat in range(max(count, 1)):
                result = run_once(scenario, model, repeat=repeat, record_dir=record_dir)
                outcome.runs.append(result)
                if on_run is not None:
                    on_run(scenario, model, result)
            outcomes.append(outcome)
    return outcomes
