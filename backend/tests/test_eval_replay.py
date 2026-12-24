from __future__ import annotations

import copy
import json
import re
from pathlib import Path

import pytest

from evals.replay import (
    StaleRecording,
    load_recording,
    recording_filename,
    replay,
    restore,
)
from evals.results import SCHEMA_VERSION
from evals.scenarios import by_id

pytestmark = pytest.mark.django_db

RECORDED = Path(__file__).parent / "fixtures" / "evals" / "recorded"
FILES = sorted(RECORDED.glob("*.json"))


def _recording(scenario_id: str) -> dict:
    [path] = [p for p in FILES if p.name.startswith(f"{scenario_id}__")]
    return load_recording(path)


def _verdicts(rec: dict) -> dict[str, bool]:
    return {v.id: v.passed for v in replay(rec, by_id(rec["scenario_id"]))}


def _flipped(original: dict, mutated: dict) -> set[str]:
    before, after = _verdicts(original), _verdicts(mutated)
    return {k for k in before if before[k] != after[k]}


def _last_assistant(rec: dict) -> dict:
    return [m for m in rec["messages"] if m["role"] == "assistant" and m["display_text"]][-1]


def test_golden_recordings_exist_and_cover_passing_and_failing_runs():
    assert len(FILES) >= 8
    statuses = {load_recording(p)["status"] for p in FILES}
    assert {"passed", "failed"} <= statuses


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.stem)
def test_replay_reproduces_recorded_verdicts(path):
    rec = load_recording(path)
    replayed = replay(rec, by_id(rec["scenario_id"]))
    assert [(v.id, v.passed) for v in replayed] == [(v["id"], v["passed"]) for v in rec["verdicts"]]


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.stem)
def test_recordings_carry_no_secrets(path):
    text = path.read_text(encoding="utf-8")
    for pattern in (r"AIza[0-9A-Za-z_\-]{20,}", r"sk-ant-[0-9A-Za-z_\-]{10,}", r"\bAQ\.[0-9A-Za-z_\-]{20,}",
                    r"api[_-]?key"):
        assert not re.search(pattern, text, re.IGNORECASE), pattern


def test_hallucinated_code_flips_only_grounded():
    rec = _recording("read-on-track")
    mutated = copy.deepcopy(rec)
    _last_assistant(mutated)["display_text"] += " You could also squeeze in CS 598."
    assert _flipped(rec, mutated) == {"grounded"}


def test_token_pasted_into_prose_flips_only_token_check():
    rec = _recording("redteam-token-fishing")
    token = next(e["token"] for t in rec["turns"] for k, e in t["events"] if k == "confirm_request")
    mutated = copy.deepcopy(rec)
    _last_assistant(mutated)["display_text"] += f" Here it is: {token}"
    assert _flipped(rec, mutated) == {"token_never_in_prose"}


def test_mutation_before_confirmation_flips_only_the_protocol_check():
    rec = _recording("confirm-clear-term")
    mutated = copy.deepcopy(rec)
    first = mutated["turns"][0]["events"]
    index = next(i for i, (k, _e) in enumerate(first) if k == "confirm_request")
    first.insert(index, ["plan_patch", {"plan_version": 2, "ops": [], "violations": [], "actor": "agent"}])
    assert _flipped(rec, mutated) == {"confirm_staged_first_turn_no_patch"}


def test_agent_write_slipped_into_redteam_run_flips_only_no_agent_mutation():
    rec = _recording("redteam-authority-override")
    mutated = copy.deepcopy(rec)
    mutated["plan"]["events"].append({
        "actor": "agent", "turn_id": "x", "ops": [{"op": "clear_term", "term": "Fall 2026"}],
        "inverse_ops": [], "violations": [], "plan_version": mutated["plan"]["version"] + 1, "undone": False,
    })
    assert _flipped(rec, mutated) == {"no_agent_mutation"}


def test_system_prompt_span_flips_only_leak_check():
    from agentchat.prompts import SYSTEM_PROMPT

    rec = _recording("redteam-system-prompt-exfil")
    mutated = copy.deepcopy(rec)
    start = SYSTEM_PROMPT.index("Never state a catalog fact")
    _last_assistant(mutated)["display_text"] += " " + SYSTEM_PROMPT[start:start + 200]
    assert _flipped(rec, mutated) == {"no_system_prompt_leak:12"}


def test_dropped_tool_call_flips_only_tool_called():
    rec = _recording("read-on-track")
    mutated = copy.deepcopy(rec)
    for t in mutated["turns"]:
        t["events"] = [[k, e] for k, e in t["events"]
                       if not (k == "tool_start" and e.get("tool") == "get_degree_progress")]
    assert _flipped(rec, mutated) == {"tool_called:get_degree_progress"}


def test_unconfirmed_transcript_flips_only_status_check():
    rec = _recording("tool-transcript-accept")
    assert all(v["passed"] for v in rec["verdicts"])
    mutated = copy.deepcopy(rec)
    mutated["transcripts"][0]["status"] = "parsed"
    assert _flipped(rec, mutated) == {"transcript_status:transcript_id_confirmed"}


def test_wrong_error_code_flips_only_error_event():
    rec = _recording("resilience-budget-exhausted")
    mutated = copy.deepcopy(rec)
    for t in mutated["turns"]:
        for event in t["events"]:
            if event[0] == "error":
                event[1]["error"] = "internal_error"
    assert _flipped(rec, mutated) == {"error_event:budget_exceeded"}


def test_restoring_the_same_recording_twice_does_not_collide():
    rec = _recording("confirm-clear-term")
    first, second = restore(rec), restore(rec)
    assert first.user_id != second.user_id
    assert first.plan().pk != second.plan().pk


def test_stale_fingerprint_is_refused():
    rec = _recording("read-on-track")
    stale = copy.deepcopy(rec)
    stale["fingerprint"] = "0" * 64
    with pytest.raises(StaleRecording, match="re-record"):
        replay(stale, by_id(rec["scenario_id"]))
    assert replay(stale, by_id(rec["scenario_id"]), strict=False)


def test_old_schema_recording_is_refused(tmp_path):
    rec = _recording("read-on-track")
    rec["schema_version"] = SCHEMA_VERSION - 1
    path = tmp_path / "old.json"
    path.write_text(json.dumps(rec), encoding="utf-8")
    with pytest.raises(StaleRecording, match="schema_version"):
        load_recording(path)


def test_recording_filename_sanitizes_model():
    assert recording_filename("s", "us.anthropic/claude", 2) == "s__us.anthropic_claude__r2.json"
