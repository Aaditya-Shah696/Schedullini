import asyncio
import threading
from unittest.mock import patch

import pytest

from agentchat.bridge import EventBridge
from core.sse import SSEEvent, decode_stream


def test_sse_encode_decode_round_trip():
    events = [
        SSEEvent("message_start", {"turn_id": "t1", "model": "claude-opus-4-8"}),
        SSEEvent("text_delta", {"text": "Hello\nworld"}),
        SSEEvent("plan_patch", {"plan_version": 4, "ops": [{"op": "add", "code": "CS 225", "term": "Fall 2026"}]}),
        SSEEvent("message_end", {"usage": {"input_tokens": 100, "output_tokens": 20}}),
    ]
    payload = "".join(e.encode() for e in events)
    decoded = decode_stream(payload)
    assert [(e.type, e.data) for e in decoded] == [(e.type, e.data) for e in events]


def test_sse_unknown_type_rejected():
    with pytest.raises(ValueError):
        SSEEvent("bogus", {})


def test_recorded_transcript_replay_through_encoder():
    """Plumbing test in the allowed sense: a recorded agent-turn event sequence
    (captured shapes, not a fake model) survives the encoder byte-exact."""
    recorded = [
        ("message_start", {"turn_id": "abc123", "model": "claude-opus-4-8"}),
        ("tool_start", {"tool": "get_degree_progress", "id": "toolu_1", "input": {}}),
        ("tool_result", {"id": "toolu_1", "content": '{"total": 40}', "is_error": False}),
        ("text_delta", {"text": "You're on track."}),
        ("suggestions", {"kind": "quick_replies", "options": ["What's left?", "Generate my plan"]}),
        ("message_end", {"turn_id": "abc123", "stop_reason": "end_turn", "iterations": 2, "usage": {}}),
    ]
    payload = "".join(SSEEvent(t, d).encode() for t, d in recorded)
    assert [(e.type, e.data) for e in decode_stream(payload)] == recorded


# --- bridge -------------------------------------------------------------------


def _drain_all(bridge: EventBridge, heartbeat=5.0):
    async def collect():
        out = []
        async for item in bridge.drain(heartbeat_seconds=heartbeat):
            out.append(item)
        return out

    return collect()


def test_bridge_delivers_in_order_and_closes():
    async def main():
        loop = asyncio.get_running_loop()
        bridge = EventBridge(loop)

        def worker():
            for i in range(5):
                bridge.emit_type("text_delta", {"text": str(i)})
            bridge.close()

        thread = threading.Thread(target=worker)
        thread.start()
        events = await _drain_all(bridge)
        thread.join()
        assert [e.data["text"] for e in events] == ["0", "1", "2", "3", "4"]

    asyncio.run(main())


def test_bridge_emit_after_close_is_dropped():
    async def main():
        loop = asyncio.get_running_loop()
        bridge = EventBridge(loop)
        bridge.close()
        bridge.emit_type("text_delta", {"text": "late"})
        events = await _drain_all(bridge)
        assert events == []

    asyncio.run(main())


def test_bridge_emit_survives_a_closed_event_loop():
    """emit() must catch RuntimeError from call_soon_threadsafe on an
    already-closed loop and mark the bridge closed, rather than raising out
    of the worker thread."""
    import asyncio as _asyncio

    async def _make_loop_and_close_it():
        loop = _asyncio.get_running_loop()
        return loop

    loop = asyncio.run(_make_loop_and_close_it())
    bridge = EventBridge(loop)
    assert not bridge.closed
    bridge.emit_type("text_delta", {"text": "after loop closed"})  # must not raise
    assert bridge.closed


def test_bridge_close_survives_a_closed_event_loop():
    import asyncio as _asyncio

    async def _make_loop_and_close_it():
        return _asyncio.get_running_loop()

    loop = asyncio.run(_make_loop_and_close_it())
    bridge = EventBridge(loop)
    bridge.close()  # must not raise even though the loop is already closed
    assert bridge.closed


def test_agent_runner_error_handlers_skip_emit_on_a_closed_bridge():
    """run_turn's except blocks must not attempt to emit on an
    already-closed bridge."""
    from agentchat.runner import AgentRunner

    class ClosedBridge:
        closed = True
        cancelled = False

        def __init__(self):
            self.calls = []

        def emit_type(self, type, data):
            self.calls.append((type, data))

    class FakeThread:
        pk = 1

    bridge = ClosedBridge()
    runner = AgentRunner.__new__(AgentRunner)
    runner.thread = FakeThread()
    runner.bridge = bridge
    runner.turn_id = "t1"

    def _boom(user_text):
        raise RuntimeError("provider exploded")

    runner._run_turn_inner = _boom
    with patch("agentchat.runner.ChatThread"):
        runner.run_turn("hi")
    assert bridge.calls == []  # never attempted to emit on a closed bridge


@pytest.mark.live_llm
@pytest.mark.django_db
def test_disconnect_through_view(settings, student, require_api_key):
    """A client that reads a couple of SSE frames then disconnects must
    leave the thread in a clean, resumable state — run_active reset to
    False, no dangling unanswered tool_use. Needs a real provider turn
    (tool calls); live_llm per house rule."""
    import json

    from django.test import AsyncClient

    from agentchat.models import ChatMessage, ChatThread

    profile, plan = student
    settings.DEV_AUTH_BYPASS = True
    thread = ChatThread.objects.create(user_id=profile.user_id, plan=plan)

    async def main():
        client = AsyncClient(headers={"X-Dev-User-Id": str(profile.user_id)})
        response = await client.post(
            f"/api/chat/threads/{thread.pk}/messages",
            data=json.dumps({"text": "What 400-level CS courses could I take, and which is easiest?"}),
            content_type="application/json",
        )
        assert response.status_code == 200
        gen = response.streaming_content
        frames_read = 0
        async for chunk in gen:
            if chunk.strip():
                frames_read += 1
            if frames_read >= 2:
                break
        # force the view generator's cleanup path (finally: cancel bridge, release turn slot) to run now, not at GC
        aclose = getattr(gen, "aclose", None)
        if aclose is not None:
            await aclose()

    asyncio.run(main())

    thread.refresh_from_db()
    assert thread.run_active is False

    tool_use_ids: set[str] = set()
    tool_result_ids: set[str] = set()
    for m in ChatMessage.objects.filter(thread=thread):
        for block in m.raw:
            if block.get("type") == "tool_use":
                tool_use_ids.add(block["id"])
            elif block.get("type") == "tool_result":
                tool_result_ids.add(block["tool_use_id"])
    assert tool_use_ids <= tool_result_ids, "a tool_use was left unanswered in the persisted transcript"


def test_bridge_cancellation_flag_crosses_threads():
    async def main():
        loop = asyncio.get_running_loop()
        bridge = EventBridge(loop)
        seen = {"cancelled": False}
        started = threading.Event()

        def worker():
            started.set()
            while not bridge.cancelled:
                pass
            seen["cancelled"] = True
            bridge.close()

        thread = threading.Thread(target=worker)
        thread.start()
        started.wait(timeout=2)
        bridge.cancel()
        await _drain_all(bridge)
        thread.join(timeout=2)
        assert seen["cancelled"]

    asyncio.run(main())


def test_bridge_heartbeat_yields_none_when_quiet():
    async def main():
        loop = asyncio.get_running_loop()
        bridge = EventBridge(loop)
        gen = bridge.drain(heartbeat_seconds=0.05)
        first = await gen.__anext__()
        assert first is None  # heartbeat
        bridge.close()

    asyncio.run(main())


# --- provider-neutral history truncation --------------------------------


def test_truncate_history_drops_whole_turns():
    from agentchat.providers.base import truncate_history

    def turn(tid: str, marker: str, n_messages: int) -> list[dict]:
        # Each message's text embeds `marker` so survival is checkable per turn.
        return [
            {"role": "user" if i % 2 == 0 else "assistant", "content": [{"type": "text", "text": f"{marker}-{i}" + "z" * 90}], "turn_id": tid}
            for i in range(n_messages)
        ]

    # t2 is tool-heavy (4 msgs, 2 user rows from tool-result round-trips) — grouping by role instead of turn_id would fragment it
    t1 = turn("t1", "T1", 2)
    t2 = turn("t2", "T2", 4)
    t3 = turn("t3", "T3", 2)
    messages = t1 + t2 + t3

    kept = truncate_history(messages, max_chars=600)
    assert all("turn_id" not in m for m in kept)  # stripped from the output

    def survived(marker: str) -> int:
        return sum(1 for m in kept for b in m["content"] if marker in b.get("text", ""))

    assert survived("T1") == 2  # the first turn is always kept even under a tight budget
    # t2 must be dropped as a WHOLE unit, never split.
    assert survived("T2") in (0, 4)
    assert survived("T3") in (0, 2)
    # turns drop oldest-first after t1; only {t1}=2, {t1,t3}=4, or {t1,t2,t3}=8
    # are reachable — a split turn would produce a count outside this set
    assert len(kept) in (2, 4, 8)
    if survived("T2") == 4:  # t2 only survives if nothing needed dropping past it
        assert survived("T3") == 2


def test_truncate_history_is_a_noop_under_budget():
    from agentchat.providers.base import truncate_history

    messages = [
        {"role": "user", "content": [{"type": "text", "text": "hi"}], "turn_id": "t1"},
        {"role": "assistant", "content": [{"type": "text", "text": "hello"}], "turn_id": "t1"},
    ]
    kept = truncate_history(messages, max_chars=10_000)
    assert kept == [{"role": "user", "content": [{"type": "text", "text": "hi"}]},
                     {"role": "assistant", "content": [{"type": "text", "text": "hello"}]}]


def test_truncate_history_never_drops_the_only_turn_even_over_budget():
    from agentchat.providers.base import truncate_history

    messages = [{"role": "user", "content": [{"type": "text", "text": "x" * 1000}], "turn_id": "t1"}]
    kept = truncate_history(messages, max_chars=10)
    assert len(kept) == 1


# --- stale <context> blocks stripped on history replay ------------------


def test_history_carries_single_context_block(db):
    """A 3-turn persisted thread replayed the way AgentRunner._run_turn_inner
    builds `history` must carry exactly ONE <context> text block: the fresh
    one for the CURRENT turn. Without stripping, turn N would see N stale
    snapshots."""
    import uuid

    from agentchat.models import ChatMessage, ChatThread
    from agentchat.providers.base import (
        strip_cache_control,
        strip_context_blocks,
        text_block,
    )

    thread = ChatThread.objects.create(user_id=uuid.uuid4())
    for i in range(3):
        ChatMessage.objects.create(
            thread=thread, role="user", turn_id=f"t{i}",
            raw=[text_block(f"<context>\nplan_version: {i}\n</context>"), text_block(f"message {i}")],
        )
        ChatMessage.objects.create(
            thread=thread, role="assistant", turn_id=f"t{i}",
            raw=[text_block(f"reply {i}")],
        )

    # mirrors what AgentRunner._run_turn_inner does when building history, then appends one fresh context block
    history = [
        {"role": m.role, "content": strip_context_blocks(strip_cache_control(m.raw))}
        for m in thread.messages.all()
    ]
    new_user_content = [text_block("<context>\nplan_version: 3\n</context>"), text_block("message 3")]
    messages = history + [{"role": "user", "content": new_user_content}]

    context_blocks = [
        b
        for m in messages
        for b in m["content"]
        if b.get("type") == "text" and b.get("text", "").startswith("<context>")
    ]
    assert len(context_blocks) == 1
    assert "plan_version: 3" in context_blocks[0]["text"]
    # non-context text from every prior turn survives; only the stale context block is stripped
    all_text = "\n".join(b.get("text", "") for m in messages for b in m["content"] if b.get("type") == "text")
    for i in range(3):
        assert f"message {i}" in all_text
        assert f"reply {i}" in all_text


# --- manual board edits surfaced to the agent as context ---------------


def test_context_includes_recent_manual_edits(student, engine):
    """A direct board edit (actor="user", e.g. a drag or the AddCourseModal —
    never an agent batch) made since the thread's last message must show up
    in the NEXT turn's <context> block, so the agent can react to what the
    student just did without a dedicated tool round-trip."""
    from agentchat.context import build_context_block
    from agentchat.models import ChatMessage, ChatThread
    from agentchat.providers.base import text_block
    from agentchat.runner import _recent_manual_edits
    from core.ops import parse_ops
    from planning import services

    profile, plan = student
    thread = ChatThread.objects.create(user_id=profile.user_id, plan=plan)

    # Turn 1: the only message so far.
    ChatMessage.objects.create(
        thread=thread, role="user", turn_id="t0",
        raw=[text_block("<context>\nplan_version: 0\n</context>"), text_block("what's my plan look like?")],
    )
    thread_messages_before = list(thread.messages.all())

    # between turn 1 and 2, a direct board edit — actor="user", what /api/plan/edits records
    services.apply_batch(
        str(profile.user_id),
        parse_ops([{"op": "add", "code": "CS 128", "term": "Fall 2026"}]),
        actor="user",
        skip_confirm_gate=True,
    )
    plan.refresh_from_db()

    recent = _recent_manual_edits(plan, thread_messages_before)
    assert len(recent) == 1
    assert recent[0].actor == "user"

    state = services.board_state_for(plan, profile)
    block = build_context_block(profile, plan, state, engine, recent_manual_edits=recent)

    line = next(line for line in block.splitlines() if line.startswith("recent_manual_edits:"))
    assert "add CS 128 (Fall 2026)" in line


def test_recent_manual_edits_excludes_agent_batches_and_respects_the_cutoff(student):
    """Two boundary cases in one: an actor="agent" batch (the agent's own
    prior turn) must never appear — the agent already knows what IT did —
    and an actor="user" edit that happened BEFORE the thread's last message
    is old news, not "recent"."""
    from agentchat.models import ChatMessage, ChatThread
    from agentchat.runner import _recent_manual_edits
    from core.ops import parse_ops
    from planning import services

    profile, plan = student
    thread = ChatThread.objects.create(user_id=profile.user_id, plan=plan)

    # Pre-existing manual edit, before any message in this thread — old news.
    services.apply_batch(
        str(profile.user_id), parse_ops([{"op": "add", "code": "CS 128", "term": "Fall 2026"}]),
        actor="user", skip_confirm_gate=True,
    )
    ChatMessage.objects.create(thread=thread, role="user", turn_id="t0", raw=[])
    thread_messages = list(thread.messages.all())

    # An agent batch after the cutoff — must be excluded regardless of timing.
    plan.refresh_from_db()
    services.apply_batch(
        str(profile.user_id), parse_ops([{"op": "add", "code": "CS 173", "term": "Fall 2026"}]),
        actor="agent", turn_id="t0", skip_confirm_gate=True,
    )
    plan.refresh_from_db()

    recent = _recent_manual_edits(plan, thread_messages)
    assert recent == []
