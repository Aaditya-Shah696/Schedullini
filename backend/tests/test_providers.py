"""Provider plumbing tests — schema derivation and canonical<->wire translation.

No model is involved: these exercise the deterministic translation layer around
the model (tool-schema generation, message/part mapping, usage/stop-reason
normalization). Per the house rule this is allowed — we never fake the model,
we only test the code that shapes requests to and parses responses from it.
"""

from __future__ import annotations

import socket
import threading

import pytest

from agentchat.providers import infer_provider
from agentchat.providers.base import (
    ToolSpec,
    cancelled_tool_results,
    extract_text,
    strip_cache_control,
    strip_context_blocks,
    to_anthropic_tool,
    to_gemini_declaration,
    tool,
    tool_result_block,
    tool_use_block,
)
from agentchat.tools import ALL_TOOLS

# --- tool schema derivation ---------------------------------------------------


def _example(
    query: str = "",
    limit: int = 10,
    codes: list[str] | None = None,
    ops: list[dict] | None = None,
    opts: dict | None = None,
) -> str:
    """A tool summary line.

    Args:
        query: free text to match.
        limit: max rows, multi-line
            continuation here.
        codes: list of course codes.
        ops: list of edit operations.
        opts: an options object.
    """
    return "{}"


def test_tool_schema_types_and_required():
    def sample(a: str, b: int = 3, c: float = 1.0, d: bool = False,
              e: list[str] | None = None, f: list[dict] | None = None, g: dict | None = None) -> str:
        """Do a thing.

        Args:
            a: the a value.
            b: the b value.
            e: some strings.
            f: some objects.
            g: an object.
        """
        return "{}"

    spec = tool(sample)
    props = spec.input_schema["properties"]
    assert spec.name == "sample"
    assert spec.description == "Do a thing."
    assert props["a"] == {"type": "string", "description": "the a value."}
    assert props["b"]["type"] == "integer"
    assert props["c"]["type"] == "number"
    assert props["d"]["type"] == "boolean"
    assert props["e"] == {"type": "array", "items": {"type": "string"}, "description": "some strings."}
    assert props["f"] == {"type": "array", "items": {"type": "object"}, "description": "some objects."}
    assert props["g"] == {"type": "object", "description": "an object."}  # dict | None unwrapped
    # only the parameter with no default is required
    assert spec.input_schema["required"] == ["a"]


def test_multiline_docstring_description_joined():
    spec = tool(_example)
    assert spec.input_schema["properties"]["limit"]["description"] == "max rows, multi-line continuation here."


def test_tool_spec_preserves_func_and_name():
    """Existing call sites/tests rely on ToolSpec.func and .name (drop-in for the
    old @beta_tool wrapper)."""
    assert callable(ALL_TOOLS[0].func)
    assert all(isinstance(t.name, str) and t.name for t in ALL_TOOLS)
    # name-sorted, deterministic tool prefix
    assert [t.name for t in ALL_TOOLS] == sorted(t.name for t in ALL_TOOLS)


# --- serialization to both providers -----------------------------------------


def test_every_real_tool_serializes_for_anthropic():
    for spec in ALL_TOOLS:
        a = to_anthropic_tool(spec)
        assert set(a) == {"name", "description", "input_schema"}
        assert a["input_schema"]["type"] == "object"


def test_every_real_tool_builds_a_valid_gemini_declaration():
    """The strongest offline check: each declaration must satisfy the Gemini
    SDK's own pydantic validation."""
    types = pytest.importorskip("google.genai.types")
    decls = [types.FunctionDeclaration(**to_gemini_declaration(spec)) for spec in ALL_TOOLS]
    tool_obj = types.Tool(function_declarations=decls)
    assert len(tool_obj.function_declarations) == len(ALL_TOOLS)


def test_gemini_schema_strips_unsupported_keywords():
    spec = ToolSpec(
        name="t",
        description="d",
        input_schema={
            "type": "object",
            "title": "drop me",
            "additionalProperties": False,
            "properties": {"x": {"type": "string", "default": "y", "title": "drop"}},
        },
        func=lambda: "{}",
    )
    decl = to_gemini_declaration(spec)
    schema = decl["parameters_json_schema"]
    assert "title" not in schema
    assert "additionalProperties" not in schema
    assert "default" not in schema["properties"]["x"]
    assert "title" not in schema["properties"]["x"]
    assert schema["properties"]["x"]["type"] == "string"


# --- canonical helpers --------------------------------------------------------


def test_strip_cache_control():
    blocks = [{"type": "text", "text": "hi", "cache_control": {"type": "ephemeral"}}]
    assert strip_cache_control(blocks) == [{"type": "text", "text": "hi"}]


def test_strip_context_blocks_removes_only_context_text():
    """Only a text block whose text STARTS WITH <context> is dropped; plain
    assistant text and tool blocks pass through untouched."""
    blocks = [
        {"type": "text", "text": "<context>\nstudent: major=CS\n</context>"},
        {"type": "text", "text": "what should I take next fall?"},
        {"type": "tool_use", "id": "1", "name": "get_degree_progress", "input": {}},
    ]
    stripped = strip_context_blocks(blocks)
    assert stripped == [
        {"type": "text", "text": "what should I take next fall?"},
        {"type": "tool_use", "id": "1", "name": "get_degree_progress", "input": {}},
    ]


def test_extract_text_skips_non_text_blocks():
    blocks = [
        {"type": "thinking", "thinking": "hmm"},
        {"type": "text", "text": "visible"},
        {"type": "tool_use", "id": "1", "name": "x", "input": {}},
    ]
    assert extract_text(blocks) == "visible"


def test_cancelled_tool_results_shape():
    pending = [tool_use_block("abc", "apply_edits", {"ops": []})]
    results = cancelled_tool_results(pending, "cancelled")
    assert results[0]["type"] == "tool_result"
    assert results[0]["tool_use_id"] == "abc"
    assert results[0]["is_error"] is True
    assert "never executed" in results[0]["content"]


# --- gemini message translation (no client, pure mapping) ---------------------


def _gemini_provider():
    from agentchat.providers.gemini import GeminiProvider

    return GeminiProvider()


def test_gemini_roles_and_tool_cycle_translation():

    g = _gemini_provider()
    messages = [
        {"role": "user", "content": [{"type": "text", "text": "plan my fall"}]},
        {"role": "assistant", "content": [
            {"type": "text", "text": "on it"},
            tool_use_block("id1", "apply_edits", {"ops": [{"op": "add", "code": "CS 128"}]}),
        ]},
        {"role": "user", "content": [tool_result_block("id1", '{"applied": true}', False)]},
    ]
    contents = g._to_contents(messages)
    assert [c.role for c in contents] == ["user", "model", "user"]
    # assistant turn: a text part + a function_call part
    model_parts = contents[1].parts
    assert any(p.text == "on it" for p in model_parts if getattr(p, "text", None))
    fcs = [p.function_call for p in model_parts if getattr(p, "function_call", None)]
    assert fcs and fcs[0].name == "apply_edits"
    assert fcs[0].args["ops"][0]["code"] == "CS 128"
    # tool_result recovers the function NAME from the earlier tool_use id
    fr_parts = [p.function_response for p in contents[2].parts if getattr(p, "function_response", None)]
    assert fr_parts and fr_parts[0].name == "apply_edits"
    assert fr_parts[0].response == {"applied": True}


def test_gemini_skips_empty_text_and_thinking_blocks():
    g = _gemini_provider()
    messages = [
        {"role": "assistant", "content": [
            {"type": "thinking", "thinking": "secret"},
            {"type": "text", "text": "   "},
            {"type": "text", "text": "kept"},
        ]},
    ]
    contents = g._to_contents(messages)
    assert len(contents) == 1
    texts = [p.text for p in contents[0].parts if getattr(p, "text", None)]
    assert texts == ["kept"]


def test_gemini_parallel_same_tool_calls_carry_matching_ids():
    """Two calls to the SAME tool in one turn are ambiguous by name alone —
    the id on both function_call and function_response lets Gemini
    correlate them."""
    g = _gemini_provider()
    messages = [
        {"role": "assistant", "content": [
            tool_use_block("call_a", "search_courses", {"subject": "CS"}),
            tool_use_block("call_b", "search_courses", {"subject": "MATH"}),
        ]},
        {"role": "user", "content": [
            tool_result_block("call_a", '{"results": ["CS 225"]}', False),
            tool_result_block("call_b", '{"results": ["MATH 221"]}', False),
        ]},
    ]
    contents = g._to_contents(messages)
    fcs = {p.function_call.id: p.function_call for p in contents[0].parts if getattr(p, "function_call", None)}
    assert fcs["call_a"].args["subject"] == "CS"
    assert fcs["call_b"].args["subject"] == "MATH"
    frs = {p.function_response.id: p.function_response for p in contents[1].parts if getattr(p, "function_response", None)}
    assert frs["call_a"].response == {"results": ["CS 225"]}
    assert frs["call_b"].response == {"results": ["MATH 221"]}
    assert frs["call_a"].name == frs["call_b"].name == "search_courses"


def test_gemini_multiple_text_part_signatures_kept_as_a_list_and_last_reattached():
    """A turn spanning several signed text parts keeps every signature on
    the canonical block; replay re-attaches the LAST one (a Part carries
    only one)."""
    import base64

    g = _gemini_provider()
    sig1, sig2 = b"sig-one", b"sig-two"
    block = {
        "type": "text",
        "text": "merged text",
        "thought_signature": [base64.b64encode(sig1).decode(), base64.b64encode(sig2).decode()],
    }
    messages = [{"role": "assistant", "content": [block]}]
    contents = g._to_contents(messages)
    text_part = next(p for p in contents[0].parts if getattr(p, "text", None))
    assert text_part.thought_signature == sig2

    # backward compat: a bare string (pre-list rows) still round-trips
    legacy_block = {"type": "text", "text": "old row", "thought_signature": base64.b64encode(sig1).decode()}
    contents2 = g._to_contents([{"role": "assistant", "content": [legacy_block]}])
    text_part2 = next(p for p in contents2[0].parts if getattr(p, "text", None))
    assert text_part2.thought_signature == sig1


def test_gemini_thought_signature_round_trips_on_tool_use():
    """Gemini 3 requires the opaque thought_signature echoed back on functionCall
    parts. It's stored base64 on the canonical tool_use block and re-attached
    (as bytes) when translating back to Gemini."""
    import base64

    g = _gemini_provider()
    sig = b"\x01\x02signature-bytes\xff"
    block = {
        "type": "tool_use",
        "id": "id1",
        "name": "get_degree_progress",
        "input": {},
        "thought_signature": base64.b64encode(sig).decode(),
    }
    messages = [{"role": "assistant", "content": [block]}]
    contents = g._to_contents(messages)
    fc_part = next(p for p in contents[0].parts if getattr(p, "function_call", None))
    assert fc_part.thought_signature == sig  # decoded back to the original bytes


def test_provider_price_returns_four_rates():
    """price() is (input, output, cache_read, cache_write); cache rates are
    real discounts off the base input rate, not zero/ignored."""
    from agentchat.providers.anthropic import AnthropicProvider
    from agentchat.providers.gemini import GeminiProvider

    a_in, a_out, a_cache_read, a_cache_write = AnthropicProvider().price("claude-opus-4-8")
    assert (a_in, a_out) == (5.0, 25.0)
    assert 0 < a_cache_read < a_in  # a cache hit is cheaper than a fresh input token
    assert a_cache_write > a_in  # a cache write costs MORE than a plain input token

    g_in, g_out, g_cache_read, g_cache_write = GeminiProvider().price("gemini-3-flash-preview")
    assert (g_in, g_out) == (0.50, 3.0)
    assert 0 < g_cache_read < g_in
    assert g_cache_write == 0.0  # no per-token write charge in the on-demand caching model used here


def test_cost_includes_cache_pricing():
    """Cache reads/writes are priced at the provider's own cache rates, not
    ignored. Result is in MILLICENTS (1/1000 cent), not whole cents, so a
    fractional-cent turn doesn't round to $0."""
    from agentchat.providers.anthropic import AnthropicProvider
    from agentchat.providers.base import Usage, cost_millicents

    provider = AnthropicProvider()
    price_in, price_out, price_cache_read, price_cache_write = provider.price("claude-opus-4-8")

    cost = cost_millicents(provider, "claude-opus-4-8", Usage(1000, 200, 5000, 2000))
    expected_dollars = (
        1000 / 1e6 * price_in + 200 / 1e6 * price_out + 5000 / 1e6 * price_cache_read + 2000 / 1e6 * price_cache_write
    )
    assert cost == round(expected_dollars * 100_000)
    assert cost > 0

    # a cache-heavy turn with tiny fresh input/output must not round to zero cost
    tiny_cost = cost_millicents(provider, "claude-opus-4-8", Usage(10, 5, 0, 0))
    assert tiny_cost > 0


def test_gemini_rate_limit_classification():
    """Per-minute 429s retry; per-day quota exhaustion fails fast (no
    pointless backoff against a cap that resets at midnight); transient 5xx
    also retries; anything else does not."""
    from google.genai import errors as genai_errors

    from agentchat.providers.gemini import _is_retryable

    def err(code, message):
        e = genai_errors.APIError.__new__(genai_errors.APIError)
        e.code = code
        e.message = message
        return e

    assert _is_retryable(err(429, "Resource exhausted: quota per minute")) is True
    assert _is_retryable(err(429, "Quota exceeded ... GenerateRequestsPerDayPerProjectPerModel-FreeTier")) is False
    assert _is_retryable(err(500, "internal")) is True
    assert _is_retryable(err(503, "unavailable")) is True
    assert _is_retryable(err(400, "bad request")) is False
    assert _is_retryable(ValueError("nope")) is False


def test_anthropic_retryable_classification():
    import anthropic

    from agentchat.providers.anthropic import _is_retryable

    def status_err(code):
        return anthropic.APIStatusError(
            "boom", response=_fake_response(code), body={"error": {"message": "boom"}}
        )

    assert _is_retryable(status_err(429)) is True
    assert _is_retryable(status_err(503)) is True
    assert _is_retryable(status_err(500)) is True
    assert _is_retryable(status_err(400)) is False
    assert _is_retryable(ValueError("nope")) is False


def _fake_response(status_code: int):
    import httpx

    return httpx.Response(status_code=status_code, request=httpx.Request("POST", "https://api.anthropic.com"))


def test_retry_transient_retries_5xx_then_succeeds():
    from agentchat.providers.base import retry_transient

    attempts = {"n": 0}

    def flaky():
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise RuntimeError("503")
        return "ok"

    result = retry_transient(flaky, lambda e: True, base_delay=0.001, max_delay=0.001)
    assert result == "ok"
    assert attempts["n"] == 3


def test_retry_transient_gives_up_on_non_retryable():
    from agentchat.providers.base import retry_transient

    with pytest.raises(ValueError):
        retry_transient(lambda: (_ for _ in ()).throw(ValueError("nope")), lambda e: False)


def test_retry_transient_respects_can_retry_guard():
    """Once text has streamed, a retry must never replay the call (would
    double-emit) — can_retry() gates that even for an otherwise-retryable
    error."""
    from agentchat.providers.base import retry_transient

    attempts = {"n": 0}

    def flaky():
        attempts["n"] += 1
        raise RuntimeError("503")

    with pytest.raises(RuntimeError):
        retry_transient(flaky, lambda e: True, can_retry=lambda: False, base_delay=0.001)
    assert attempts["n"] == 1


def test_gemini_response_dict_wrapping():
    g = _gemini_provider()
    assert g._response_dict('{"a": 1}') == {"a": 1}
    assert g._response_dict('["x"]') == {"result": ["x"]}
    assert g._response_dict("not json") == {"content": "not json"}
    assert g._response_dict({"k": "v"}) == {"k": "v"}


def test_gemini_stop_reason_and_usage_mapping():
    g = _gemini_provider()
    assert g._stop_reason(None, has_tool_calls=True) == "tool_use"

    class FR:
        name = "STOP"

    assert g._stop_reason(FR(), has_tool_calls=False) == "end_turn"

    class Meta:
        prompt_token_count = 100
        candidates_token_count = 20
        thoughts_token_count = 5
        cached_content_token_count = 40

    u = g._usage(Meta())
    # input_tokens excludes cache_read (Gemini's prompt_token_count includes
    # cached-hit tokens, unlike Anthropic) so cost accounting doesn't double-bill
    assert (u.input_tokens, u.output_tokens, u.cache_read) == (60, 25, 40)  # output folds in thinking
    assert g._usage(None).input_tokens == 0


def test_gemini_thinking_config_by_model_family():
    g = _gemini_provider()
    # SDK coerces the string to a ThinkingLevel enum ("HIGH") — accept either.
    level = g._thinking("gemini-3.1-pro-preview", "high").thinking_level
    assert str(getattr(level, "value", level)).upper() == "HIGH"
    assert g._thinking("gemini-2.5-pro", "high").thinking_budget == -1
    assert g._thinking("gemini-2.5-flash", "low").thinking_budget == 1024


# --- gemini transport-error mapping (real sockets, no model) ------------------
#
# The genai SDK wraps HTTP status failures in genai_errors.APIError but lets
# httpx/httpx2 transport errors escape raw. These point a real client at a local socket
# that refuses / hangs up / stalls, so a REAL httpx error flows through the
# provider. No model response is faked: the request never reaches a model.


def _closed_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture(params=["refused", "hangup", "stall"])
def unreachable_gemini_base_url(request):
    """A local base URL that fails at the transport layer:
    refused -> nothing listening (ConnectError; ConnectTimeout on Windows),
    hangup  -> accepts then closes before responding (ReadError/RemoteProtocolError),
    stall   -> accepts, reads, never responds (ReadTimeout)."""
    if request.param == "refused":
        yield f"http://127.0.0.1:{_closed_port()}"
        return
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen()
    held: list[socket.socket] = []

    def serve() -> None:
        while True:
            try:
                conn, _ = srv.accept()
            except OSError:
                return  # listener closed at teardown
            if request.param == "hangup":
                conn.close()
            else:
                held.append(conn)  # keep it open; the client times out

    threading.Thread(target=serve, daemon=True).start()
    yield f"http://127.0.0.1:{srv.getsockname()[1]}"
    srv.close()
    for conn in held:
        conn.close()


def _gemini_provider_at(base_url: str, settings):
    from google import genai
    from google.genai import types

    settings.GEMINI_API_KEY = "test-key-not-used"  # passes check_configured(); never leaves localhost
    g = _gemini_provider()
    # timeout is in ms; short so "stall" fails fast and "refused" never waits out OS SYN retries.
    g._client = genai.Client(
        api_key=settings.GEMINI_API_KEY,
        vertexai=False,
        http_options=types.HttpOptions(base_url=base_url, timeout=500),
    )
    return g


def _assert_gemini_network_error(excinfo) -> None:
    import httpx
    import httpx2

    err = excinfo.value
    assert err.message.startswith("gemini network error:")
    assert err.status_code is None
    assert isinstance(err.__cause__, (httpx.TransportError, httpx2.TransportError))


def test_gemini_stream_turn_maps_transport_error_to_provider_error(unreachable_gemini_base_url, settings):
    """Without this mapping a dropped connection escapes as a raw httpx error
    and AgentRunner reports internal_error instead of provider_error."""
    from agentchat.providers.base import ProviderAPIError

    g = _gemini_provider_at(unreachable_gemini_base_url, settings)
    deltas: list[str] = []
    with pytest.raises(ProviderAPIError) as excinfo:
        g.stream_turn(
            model="gemini-3-flash-preview",
            system="s",
            messages=[{"role": "user", "content": [{"type": "text", "text": "hi"}]}],
            tools=[],
            max_tokens=16,
            effort="low",
            long_context=False,
            on_text_delta=deltas.append,
        )
    _assert_gemini_network_error(excinfo)
    assert deltas == []


def test_gemini_complete_maps_transport_error_to_provider_error(unreachable_gemini_base_url, settings):
    from agentchat.providers.base import ProviderAPIError

    g = _gemini_provider_at(unreachable_gemini_base_url, settings)
    with pytest.raises(ProviderAPIError) as excinfo:
        g.complete(model="gemini-3-flash-preview", system="s", user_text="hi", max_tokens=16)
    _assert_gemini_network_error(excinfo)


# --- provider inference -------------------------------------------------------


@pytest.mark.parametrize(
    "model,expected",
    [
        ("claude-opus-4-8", "anthropic"),
        ("claude-sonnet-5", "anthropic"),
        ("gemini-2.5-pro", "gemini"),
        ("gemini-3.1-pro-preview", "gemini"),
    ],
)
def test_infer_provider(model, expected):
    assert infer_provider(model) == expected
