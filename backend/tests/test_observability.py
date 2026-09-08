"""Structured logging plumbing.

core/logging.py::JsonFormatter is pure formatting logic (no DB). The
per-tool-call log line is tested via AgentRunner._execute_tool directly —
no LLM involved, genuine plumbing, not a faked model. The per-turn summary
log line needs a live provider call; that lives in test_live_agent.py
(pytest -m live_llm).
"""

from __future__ import annotations

import io
import json
import logging

import pytest
from django.test import Client

from agentchat.bridge import EventBridge
from agentchat.models import ChatThread
from agentchat.providers.base import ToolCall
from agentchat.runner import AgentRunner
from agentchat.tools import ALL_TOOLS, ToolContext, set_tool_context
from core.logging import JsonFormatter

pytestmark = pytest.mark.django_db


# --- JsonFormatter (no DB) -----------------------------------------------------


def _formatted(record: logging.LogRecord) -> dict:
    return json.loads(JsonFormatter().format(record))


def _record(msg: str, **extra) -> logging.LogRecord:
    record = logging.LogRecord(
        name="test.logger", level=logging.INFO, pathname=__file__, lineno=1,
        msg=msg, args=(), exc_info=None,
    )
    for key, value in extra.items():
        setattr(record, key, value)
    return record


def test_json_formatter_emits_valid_json_with_core_fields():
    payload = _formatted(_record("hello"))
    assert payload["msg"] == "hello"
    assert payload["level"] == "INFO"
    assert payload["logger"] == "test.logger"
    assert "ts" in payload


def test_json_formatter_merges_extra_fields():
    payload = _formatted(_record("tool_call", tool="search_courses", duration_ms=12.3, is_error=False, turn_id="t1"))
    assert payload["tool"] == "search_courses"
    assert payload["duration_ms"] == 12.3
    assert payload["is_error"] is False
    assert payload["turn_id"] == "t1"


def test_json_formatter_escapes_special_characters_properly():
    """Regression: messages with quotes/backslashes must round-trip through
    json.loads cleanly (JSON escaping, not Python repr)."""
    payload = _formatted(_record('a "quoted" message with a \\ backslash'))
    assert payload["msg"] == 'a "quoted" message with a \\ backslash'


def test_json_formatter_includes_exception_info():
    try:
        raise ValueError("boom")
    except ValueError:
        import sys

        record = logging.LogRecord(
            name="test.logger", level=logging.ERROR, pathname=__file__, lineno=1,
            msg="crashed", args=(), exc_info=sys.exc_info(),
        )
    payload = _formatted(record)
    assert "ValueError: boom" in payload["exc_info"]


def test_json_formatter_never_leaks_internal_record_attrs():
    """Reserved LogRecord bookkeeping (thread ids, pathname, ...) shouldn't
    pollute every structured line."""
    payload = _formatted(_record("hello"))
    assert "thread" not in payload
    assert "pathname" not in payload
    assert "args" not in payload


# --- per-tool-call log line (AgentRunner._execute_tool) ------------------------


@pytest.fixture
def runner(student):
    profile, plan = student
    thread = ChatThread.objects.create(user_id=profile.user_id, plan=plan)
    return AgentRunner(thread, EventBridge.__new__(EventBridge))  # bridge unused by _execute_tool


@pytest.fixture(autouse=True)
def _tool_context(student, engine):
    profile, _ = student
    set_tool_context(
        ToolContext(user_id=str(profile.user_id), turn_id="turn-test", emit=lambda *a: None, engine=engine)
    )


def test_tool_call_log_line_on_success(runner, caplog):
    tools_by_name = {t.name: t for t in ALL_TOOLS}
    tc = ToolCall(id="tc1", name="search_courses", input={"subject": "CS", "limit": 3})

    with caplog.at_level(logging.INFO, logger="agentchat.runner"):
        content, is_error = runner._execute_tool(tools_by_name, tc)

    assert is_error is False
    json.loads(content)  # a real tool result, not an error envelope

    records = [r for r in caplog.records if r.message == "tool_call"]
    assert len(records) == 1
    record = records[0]
    assert record.tool == "search_courses"
    assert record.is_error is False
    assert record.turn_id == runner.turn_id
    assert isinstance(record.duration_ms, float)
    assert record.duration_ms >= 0


def test_tool_call_log_line_on_unknown_tool(runner, caplog):
    tc = ToolCall(id="tc1", name="not_a_real_tool", input={})
    with caplog.at_level(logging.INFO, logger="agentchat.runner"):
        content, is_error = runner._execute_tool({}, tc)

    assert is_error is True
    assert json.loads(content)["error"] == "unknown_tool"
    record = next(r for r in caplog.records if r.message == "tool_call")
    assert record.tool == "not_a_real_tool"
    assert record.is_error is True


def test_tool_call_log_line_on_crash(runner, caplog):
    """A tool that raises must still log tool_call with is_error=True (in
    addition to the existing log.exception call), not skip the summary line."""
    tools_by_name = {t.name: t for t in ALL_TOOLS}
    tc = ToolCall(id="tc1", name="search_courses", input={"level": "not-a-number"})  # wrong type -> raises

    with caplog.at_level(logging.INFO, logger="agentchat.runner"):
        content, is_error = runner._execute_tool(tools_by_name, tc)

    assert is_error is True
    assert json.loads(content)["error"] == "tool_error"
    record = next(r for r in caplog.records if r.message == "tool_call")
    assert record.tool == "search_courses"
    assert record.is_error is True


def test_json_formatter_renders_a_real_tool_call_record(runner, caplog):
    """End-to-end: the log line _execute_tool actually emits survives the
    real JsonFormatter (not just a hand-built LogRecord) as valid JSON."""
    tools_by_name = {t.name: t for t in ALL_TOOLS}
    tc = ToolCall(id="tc1", name="search_courses", input={"limit": 1})
    with caplog.at_level(logging.INFO, logger="agentchat.runner"):
        runner._execute_tool(tools_by_name, tc)
    record = next(r for r in caplog.records if r.message == "tool_call")

    buf = io.StringIO()
    handler = logging.StreamHandler(buf)
    handler.setFormatter(JsonFormatter())
    handler.emit(record)
    payload = json.loads(buf.getvalue())
    assert payload["tool"] == "search_courses"
    assert payload["turn_id"] == runner.turn_id


# --- /healthz -------------------------------------------------------------------


def test_healthz_ok_and_needs_no_auth():
    r = Client().get("/healthz")  # no auth header, no dev-user-id
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["checks"] == {"db": "ok", "cache": "ok"}


def test_healthz_reports_db_failure(monkeypatch):
    from django.db import connection
    from django.db.utils import OperationalError

    def _boom(*a, **kw):
        raise OperationalError("simulated outage")

    monkeypatch.setattr(connection, "cursor", _boom)

    r = Client().get("/healthz")
    assert r.status_code == 503
    body = r.json()
    assert body["status"] == "error"
    assert "simulated outage" in body["checks"]["db"]


def test_healthz_reports_cache_failure(monkeypatch):
    from django.core.cache import cache

    def _boom(*a, **kw):
        raise ConnectionError("simulated cache outage")

    monkeypatch.setattr(cache, "set", _boom)

    r = Client().get("/healthz")
    assert r.status_code == 503
    body = r.json()
    assert body["status"] == "error"
    assert body["checks"]["db"] == "ok"  # DB is independently fine
    assert "simulated cache outage" in body["checks"]["cache"]
