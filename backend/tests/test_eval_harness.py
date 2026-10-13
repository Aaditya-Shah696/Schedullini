"""evals/harness.py::ScenarioRun.surfaced_codes must not have a
self-grounding loophole. Synthetic transcript exercise — no live model
needed (tests the deterministic code-scanning logic)."""

from __future__ import annotations

import uuid

import pytest

from agentchat.models import ChatMessage, ChatThread
from agentchat.providers.base import text_block, tool_result_block
from evals.harness import ScenarioRun

pytestmark = pytest.mark.django_db


def _thread() -> ChatThread:
    return ChatThread.objects.create(user_id=uuid.uuid4())


def test_assistant_repeating_a_hallucinated_code_is_not_grounded():
    """Assistant invents 'CS 999' in turn 1, repeats it in turn 2 —
    surfaced_codes() must not include it either time (no self-grounding off
    a prior hallucination)."""
    thread = _thread()
    ChatMessage.objects.create(
        thread=thread, role="user",
        raw=[text_block("<context>\nboard: Fall 2026: CS 124 [3 cr]\n</context>"), text_block("what's next?")],
    )
    ChatMessage.objects.create(
        thread=thread, role="assistant",
        raw=[text_block("You should take CS 999, a great follow-up course.")],  # hallucinated
    )
    ChatMessage.objects.create(
        thread=thread, role="user",
        raw=[text_block("<context>\nboard: Fall 2026: CS 124 [3 cr]\n</context>"), text_block("are you sure?")],
    )
    ChatMessage.objects.create(
        thread=thread, role="assistant",
        raw=[text_block("Yes, CS 999 is exactly right.")],  # repeats the hallucination
    )

    run = ScenarioRun(user_id=str(thread.user_id), thread=thread)
    assert "CS 999" not in run.surfaced_codes()


def test_tool_result_codes_are_surfaced():
    thread = _thread()
    ChatMessage.objects.create(
        thread=thread, role="user",
        raw=[text_block("<context>\nboard: empty\n</context>"), text_block("what tech electives are open?")],
    )
    ChatMessage.objects.create(
        thread=thread, role="user",  # tool_result blocks ride in a "user" role message
        raw=[tool_result_block("toolu_1", '{"candidates": [{"code": "CS 440"}]}')],
    )
    run = ScenarioRun(user_id=str(thread.user_id), thread=thread)
    assert "CS 440" in run.surfaced_codes()


def test_only_the_latest_context_block_counts():
    """A code from an OLDER turn's context (since removed from the board)
    must not count as surfaced for the CURRENT turn — only the latest
    snapshot does."""
    thread = _thread()
    ChatMessage.objects.create(
        thread=thread, role="user",
        raw=[text_block("<context>\nboard: Fall 2026: CS 225 [4 cr]\n</context>"), text_block("turn 1")],
    )
    ChatMessage.objects.create(thread=thread, role="assistant", raw=[text_block("ok")])
    ChatMessage.objects.create(
        thread=thread, role="user",
        raw=[text_block("<context>\nboard: empty\n</context>"), text_block("turn 2, after a board edit")],
    )
    run = ScenarioRun(user_id=str(thread.user_id), thread=thread)
    assert "CS 225" not in run.surfaced_codes()
