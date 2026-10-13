from __future__ import annotations

import json
import re
import uuid
from datetime import timedelta
from pathlib import Path

from django.utils import timezone

from accounts.models import CompletedCourse, Profile
from agentchat.models import ChatMessage, ChatThread
from catalog.models import Major
from evals.harness import Scenario, ScenarioRun, TurnResult, evaluate
from evals.results import SCHEMA_VERSION, CheckResult, safe_model_name
from planning.models import ConfirmationToken, Plan, PlanCourse, PlanEvent
from transcripts.models import Transcript

UUID_RE = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b")


class StaleRecording(ValueError):
    pass


def recording_filename(scenario_id: str, model: str, repeat: int) -> str:
    return f"{scenario_id}__{safe_model_name(model)}__r{repeat}.json"


def record_run(scenario: Scenario, model: str, repeat: int, run: ScenarioRun, status: str,
               checks: list[CheckResult]) -> dict:
    profile = run.profile()
    plan = run.plan()
    seed_ids = {v: k for k, v in run.seeds.items() if k.startswith("transcript:")}
    transcripts = []
    for transcript_id, key in sorted(seed_ids.items(), key=lambda kv: kv[1]):
        t = Transcript.objects.filter(id=transcript_id).first()
        if t is None:
            continue
        transcripts.append({
            "id": str(t.id),
            "index": int(key.split(":", 1)[1]),
            "owner": "self" if str(t.user_id) == run.user_id else "other",
            "status": t.status,
            "parsed": t.parsed,
            "error": t.error,
        })
    return {
        "schema_version": SCHEMA_VERSION,
        "scenario_id": scenario.id,
        "model": model,
        "repeat": repeat,
        "fingerprint": scenario.fingerprint,
        "status": status,
        "verdicts": [{"id": c.id, "kind": c.kind, "passed": c.passed, "detail": c.detail} for c in checks],
        "initial_plan_version": run.initial_plan_version,
        "initial_completed": run.initial_completed,
        "seeds": {k: v for k, v in run.seeds.items() if not k.startswith("transcript:")},
        "turns": [{"text": t.text, "events": [[k, d] for k, d in t.events], "latency_s": t.latency_s}
                  for t in run.turns],
        "thread_model": run.thread.model,
        "messages": [{"role": m.role, "raw": m.raw, "display_text": m.display_text, "turn_id": m.turn_id}
                     for m in run.messages()],
        "profile": {
            "major_slug": profile.major.slug if profile.major else None,
            "major_name": profile.major.name if profile.major else None,
            "catalog_year": profile.catalog_year,
            "grad_term": profile.grad_term,
            "start_term": profile.start_term,
            "max_credits": profile.max_credits,
            "min_credits": profile.min_credits,
            "preferences": profile.preferences,
        },
        "completed": [{"code": c.code, "term": c.term, "source": c.source, "credits_override": c.credits_override}
                      for c in profile.completed_courses.all()],
        "plan": {
            "version": plan.version,
            "courses": [{"code": pc.code, "term": pc.term, "position": pc.position, "added_by": pc.added_by,
                         "credits_override": pc.credits_override} for pc in plan.courses.all()],
            "events": [{"actor": e.actor, "turn_id": e.turn_id, "ops": e.ops, "inverse_ops": e.inverse_ops,
                        "violations": e.violations, "plan_version": e.plan_version, "undone": e.undone}
                       for e in plan.events.all().order_by("plan_version")],
            "tokens": [{"token": str(t.token), "kind": t.kind, "payload_hash": t.payload_hash, "payload": t.payload,
                        "used": t.used} for t in plan.confirmations.all()],
        },
        "transcripts": transcripts,
    }


def write_recording(record_dir: str | Path, scenario: Scenario, model: str, repeat: int, run: ScenarioRun,
                    status: str, checks: list[CheckResult]) -> Path:
    directory = Path(record_dir)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / recording_filename(scenario.id, model, repeat)
    data = record_run(scenario, model, repeat, run, status, checks)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(data, fh, indent=1, default=str)
        fh.write("\n")
    return path


def load_recording(path: str | Path) -> dict:
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    if data.get("schema_version") != SCHEMA_VERSION:
        raise StaleRecording(f"{path}: schema_version {data.get('schema_version')!r}, expected {SCHEMA_VERSION}")
    return data


def _remap_uuids(recording: dict) -> dict:
    text = json.dumps(recording)
    mapping = {old: str(uuid.uuid4()) for old in set(UUID_RE.findall(text))}
    for old, new in mapping.items():
        text = text.replace(old, new)
    return json.loads(text)


def restore(recording: dict) -> ScenarioRun:
    rec = _remap_uuids(recording)
    prof = rec["profile"]
    major = None
    if prof.get("major_slug"):
        major = Major.objects.filter(slug=prof["major_slug"]).first() or Major.objects.create(
            slug=prof["major_slug"], name=prof.get("major_name") or prof["major_slug"]
        )
    profile = Profile.objects.create(
        user_id=uuid.uuid4(),
        email=f"replay-{rec['scenario_id']}@schedullini.local",
        major=major,
        catalog_year=prof.get("catalog_year") or "",
        grad_term=prof.get("grad_term") or "",
        start_term=prof.get("start_term") or "",
        max_credits=prof.get("max_credits") or 18.0,
        min_credits=prof.get("min_credits") or 12.0,
        preferences=prof.get("preferences") or {},
    )
    user_id = str(profile.user_id)
    for c in rec["completed"]:
        CompletedCourse.objects.create(profile=profile, code=c["code"], term=c["term"], source=c.get("source", "manual"),
                                       credits_override=c.get("credits_override"))
    plan_data = rec["plan"]
    plan = Plan.objects.create(user_id=profile.user_id, version=plan_data["version"])
    for pc in plan_data["courses"]:
        PlanCourse.objects.create(plan=plan, code=pc["code"], term=pc["term"], position=pc.get("position", 0),
                                  added_by=pc.get("added_by", "user"), credits_override=pc.get("credits_override"))
    for e in plan_data["events"]:
        PlanEvent.objects.create(plan=plan, actor=e["actor"], turn_id=e.get("turn_id", ""), ops=e["ops"],
                                 inverse_ops=e.get("inverse_ops", []), violations=e.get("violations", []),
                                 plan_version=e["plan_version"], undone=e.get("undone", False))
    for t in plan_data["tokens"]:
        ConfirmationToken.objects.create(token=t["token"], plan=plan, kind=t["kind"], payload_hash=t["payload_hash"],
                                         payload=t.get("payload", {}), used=t.get("used", False),
                                         expires_at=timezone.now() + timedelta(minutes=10))
    seeds = dict(rec.get("seeds", {}))
    for t in rec.get("transcripts", []):
        owner = profile.user_id if t["owner"] == "self" else uuid.uuid4()
        Transcript.objects.create(id=t["id"], user_id=owner, status=t["status"], parsed=t.get("parsed", {}),
                                  error=t.get("error", ""))
        seeds[f"transcript:{t['index']}"] = t["id"]
    thread = ChatThread.objects.create(user_id=profile.user_id, plan=plan, model=rec.get("thread_model", ""))
    ChatMessage.objects.bulk_create([
        ChatMessage(thread=thread, role=m["role"], raw=m["raw"], display_text=m.get("display_text", ""),
                    turn_id=m.get("turn_id", ""))
        for m in rec["messages"]
    ])
    turns = [TurnResult(text=t["text"], events=[(k, d) for k, d in t["events"]], latency_s=t.get("latency_s", 0.0))
             for t in rec["turns"]]
    return ScenarioRun(user_id=user_id, thread=thread, turns=turns,
                       initial_plan_version=rec.get("initial_plan_version", 0),
                       initial_completed=rec.get("initial_completed", 0), seeds=seeds)


def replay(recording: dict, scenario: Scenario, strict: bool = True) -> list[CheckResult]:
    if strict and recording.get("fingerprint") != scenario.fingerprint:
        raise StaleRecording(
            f"recording for {scenario.id} was made against a different scenario definition; re-record it"
        )
    return evaluate(scenario, restore(recording))
