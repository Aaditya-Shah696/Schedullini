"""`sync_catalog._fetch()`'s retry logic, tested directly against a mocked
`requests.get` (transport-layer plumbing, not the LLM — house rule against
mocking doesn't apply here).

Split into its own module because test_sync_catalog.py's `fake_fetch`
fixture is `autouse` and replaces `Command._fetch` wholesale — exactly the
method under test here.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from unittest.mock import Mock

import pytest
from django.core.management.base import CommandError

from catalog.management.commands.sync_catalog import Command


def _cmd() -> Command:
    cmd = Command()
    cmd.min_interval = 0.0
    cmd._last_request = 0.0
    return cmd


def _resp(status_code: int, body: bytes = b"<root/>") -> Mock:
    resp = Mock()
    resp.status_code = status_code
    resp.content = body
    return resp


@pytest.mark.parametrize("status", [202, 429, 500, 502, 503, 504])
def test_fetch_retries_transient_status_then_succeeds(monkeypatch, status):
    """Course Explorer returns 202 ("still generating this response, try
    again") mid-sweep; it must be retried exactly like 429/5xx, not raised
    immediately."""
    calls = [_resp(status), _resp(200)]
    get = Mock(side_effect=calls)
    monkeypatch.setattr("catalog.management.commands.sync_catalog.requests.get", get)
    monkeypatch.setattr("catalog.management.commands.sync_catalog.time.sleep", lambda _: None)

    root = _cmd()._fetch("https://example.test/x.xml")

    assert isinstance(root, ET.Element)
    assert get.call_count == 2


def test_fetch_raises_after_exhausting_retries_on_persistent_202(monkeypatch):
    get = Mock(return_value=_resp(202))
    monkeypatch.setattr("catalog.management.commands.sync_catalog.requests.get", get)
    monkeypatch.setattr("catalog.management.commands.sync_catalog.time.sleep", lambda _: None)

    with pytest.raises(CommandError, match="202"):
        _cmd()._fetch("https://example.test/x.xml")

    assert get.call_count == Command._FETCH_ATTEMPTS


def test_fetch_raises_immediately_on_non_retryable_status(monkeypatch):
    get = Mock(return_value=_resp(404))
    monkeypatch.setattr("catalog.management.commands.sync_catalog.requests.get", get)
    sleep = Mock()
    monkeypatch.setattr("catalog.management.commands.sync_catalog.time.sleep", sleep)

    with pytest.raises(CommandError, match="404"):
        _cmd()._fetch("https://example.test/x.xml")

    assert get.call_count == 1
    sleep.assert_not_called()
