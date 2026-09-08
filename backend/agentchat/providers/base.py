"""Provider-neutral core: canonical message format, tool registry, interface.

## Canonical message format (the internal contract)

  text        {"type": "text", "text": str}
  tool call   {"type": "tool_use", "id": str, "name": str, "input": dict}
  tool result {"type": "tool_result", "tool_use_id": str, "is_error": bool,
               "content": str}

Messages are {"role": "user"|"assistant", "content": [block, ...]}.
Every provider adapter translates canonical <-> its own wire format and
always persists canonical.

## Tool registry

`ToolSpec` wraps a plain function + Google-style docstring; `tool()`
derives the JSON Schema from the signature + docstring. `.name` and
`.func` are used by call sites and tests.
"""

from __future__ import annotations

import inspect
import json
import logging
import random
import re
import time
import types as _pytypes
import typing
from dataclasses import dataclass
from typing import Any, Callable, Optional, Protocol, runtime_checkable

log = logging.getLogger(__name__)


class ProviderAPIError(Exception):
    """Normalized provider API failure (each adapter wraps its SDK's error).

    Lets AgentRunner emit one `provider_error` event without importing any
    provider SDK.
    """

    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def retry_transient(
    call: "Callable[[], Any]",
    is_retryable: "Callable[[Exception], bool]",
    *,
    attempts: int = 5,
    base_delay: float = 5.0,
    max_delay: float = 30.0,
    can_retry: "Callable[[], bool]" = lambda: True,
) -> Any:
    """Run `call()` with exponential backoff + jitter on transient failures:
    429 rate limits and transient 5xx (500/502/503/504). A persistent
    failure still raises after the last attempt. `can_retry` guards
    mid-stream retries."""
    for attempt in range(attempts):
        try:
            return call()
        except Exception as e:  # noqa: BLE001 - re-raised unless it's retryable
            if attempt == attempts - 1 or not is_retryable(e) or not can_retry():
                raise
            delay = min(max_delay, base_delay * (2 ** attempt)) + random.uniform(0, 1.5)
            log.warning("transient upstream failure (attempt %d/%d) — backing off %.1fs", attempt + 1, attempts, delay)
            time.sleep(delay)


# --- canonical block constructors --------------------------------------------


def text_block(text: str) -> dict:
    return {"type": "text", "text": text}


def tool_use_block(id: str, name: str, input: dict) -> dict:
    return {"type": "tool_use", "id": id, "name": name, "input": input}


def tool_result_block(tool_use_id: str, content: str, is_error: bool = False) -> dict:
    return {"type": "tool_result", "tool_use_id": tool_use_id, "is_error": is_error, "content": content}


# --- canonical block helpers (provider-neutral; operate on plain dicts) -------


def strip_cache_control(blocks: list[dict]) -> list[dict]:
    """Remove `cache_control` markers before persisting / replaying content.

    cache_control belongs only on the outbound request's newest turn; if
    replayed from storage, every past turn would carry a breakpoint and
    exceed Anthropic's 4-breakpoint cap.
    """
    return [{k: v for k, v in block.items() if k != "cache_control"} for block in blocks]


def strip_context_blocks(blocks: list[dict]) -> list[dict]:
    """Remove text blocks starting with "<context>" before replaying history.

    The context block reflects "now" and is persisted for audit, but must
    not be replayed verbatim or the model sees N stale snapshots. Persisted
    rows are untouched — this only filters the outbound wire content.
    """
    return [b for b in blocks if not (b.get("type") == "text" and b.get("text", "").startswith("<context>"))]


def truncate_history(messages: list[dict], max_chars: int) -> list[dict]:
    """Drop the oldest complete turns until under `max_chars`, keeping at
    least the first turn.

    Groups by `turn_id`, not role — one turn can span several role="user"
    messages, so grouping by role could split a tool_use from its result.
    `turn_id` is stripped from the returned dicts.

    Provider-neutral: this is Gemini's only history management. Anthropic's
    context-management beta layers on top of this, not instead of it.
    """
    if not messages:
        return messages

    order: list[str] = []
    groups: dict[str, list[dict]] = {}
    for i, m in enumerate(messages):
        tid = m.get("turn_id") or f"__untagged_{i}__"  # never grouped with a real turn
        if tid not in groups:
            groups[tid] = []
            order.append(tid)
        groups[tid].append(m)

    def strip_tid(m: dict) -> dict:
        return {"role": m["role"], "content": m["content"]}

    if len(order) <= 1:
        return [strip_tid(m) for m in messages]

    def group_size(tid: str) -> int:
        return sum(len(json.dumps(m.get("content"), default=str)) for m in groups[tid])

    total = sum(group_size(t) for t in order)
    kept = list(order)
    while total > max_chars and len(kept) > 1:
        dropped = kept.pop(1)  # kept[0] (the first turn) is never dropped
        total -= group_size(dropped)
    return [strip_tid(m) for tid in kept for m in groups[tid]]


def cancelled_tool_results(tool_uses: list[dict], reason: str) -> list[dict]:
    """Synthetic tool_result blocks for tool_use blocks that never ran.

    Every assistant tool_use must be answered by a matching tool_result in the
    next user message, on every provider. When a turn ends early (client
    disconnect, iteration cap) with pending tool calls, the stored transcript
    must still be well-formed or every later turn breaks on replay.
    """
    return [
        tool_result_block(
            tool_use_id=block.get("id"),
            content=f"This tool call never executed: {reason}. The action was NOT performed.",
            is_error=True,
        )
        for block in tool_uses
    ]


def extract_text(content_blocks: list[dict]) -> str:
    return "\n".join(b.get("text", "") for b in content_blocks if b.get("type") == "text").strip()


def tool_uses_in(content_blocks: list[dict]) -> list[dict]:
    return [b for b in content_blocks if b.get("type") == "tool_use"]


# --- provider dataclasses ----------------------------------------------------


@dataclass
class ToolCall:
    id: str
    name: str
    input: dict


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read: int = 0
    cache_write: int = 0


def cost_millicents(provider: "Provider", model: str, usage: "Usage") -> int:
    """Shared cost formula, in millicents (1/1000 cent). `input_tokens`/
    `cache_read` must be non-overlapping buckets (each adapter's Usage
    mapping is responsible for that)."""
    price_in, price_out, price_cache_read, price_cache_write = provider.price(model)
    dollars = (
        usage.input_tokens / 1e6 * price_in
        + usage.output_tokens / 1e6 * price_out
        + usage.cache_read / 1e6 * price_cache_read
        + usage.cache_write / 1e6 * price_cache_write
    )
    return round(dollars * 100_000)  # $1 = 100,000 millicents


@dataclass
class TurnResult:
    """One model round-trip's outcome, provider-neutral.

    assistant_blocks are canonical content blocks (text + tool_use) to persist
    and replay. tool_calls is the subset the loop must execute. stop_reason is
    normalized loosely ("end_turn" | "tool_use" | "max_tokens" | ...).
    """

    assistant_blocks: list[dict]
    tool_calls: list[ToolCall]
    usage: Usage
    stop_reason: str


# --- tool registry -----------------------------------------------------------


@dataclass
class ToolSpec:
    name: str
    description: str
    input_schema: dict  # JSON Schema (object)
    func: Callable[..., str]

    def __call__(self, *args, **kwargs) -> str:  # convenience; tools are plain callables
        return self.func(*args, **kwargs)


def _unwrap_optional(annotation: Any) -> Any:
    """X | None / Optional[X] -> X (for schema purposes)."""
    origin = typing.get_origin(annotation)
    if origin is typing.Union or origin is getattr(_pytypes, "UnionType", None):
        non_none = [a for a in typing.get_args(annotation) if a is not type(None)]
        if len(non_none) == 1:
            return non_none[0]
    return annotation


def _json_schema_for(annotation: Any) -> dict:
    annotation = _unwrap_optional(annotation)
    origin = typing.get_origin(annotation)
    args = typing.get_args(annotation)
    if annotation is str:
        return {"type": "string"}
    if annotation is bool:
        return {"type": "boolean"}
    if annotation is int:
        return {"type": "integer"}
    if annotation is float:
        return {"type": "number"}
    if annotation is dict or origin is dict:
        return {"type": "object"}
    if annotation is list or origin in (list, typing.List):
        item = args[0] if args else Any
        item = _unwrap_optional(item)
        if item is dict or typing.get_origin(item) is dict:
            return {"type": "array", "items": {"type": "object"}}
        if item is str:
            return {"type": "array", "items": {"type": "string"}}
        if item is int:
            return {"type": "array", "items": {"type": "integer"}}
        if item is float:
            return {"type": "array", "items": {"type": "number"}}
        return {"type": "array", "items": {"type": "string"}}
    return {"type": "string"}


_ARGS_SPLIT = re.compile(r"\n\s*Args:\s*\n")
_SECTION_SPLIT = re.compile(r"\n\s*(?:Returns|Raises|Yields|Examples?):\s*\n")


def _parse_docstring(doc: str | None, param_names: list[str]) -> tuple[str, dict[str, str]]:
    """(summary, {param: description}) from a Google-style docstring.

    A new param entry starts only when the stripped line begins with an actual
    parameter name followed by a colon, so descriptions may contain colons and
    span multiple lines without confusing the parser.
    """
    doc = inspect.cleandoc(doc or "")
    parts = _ARGS_SPLIT.split(doc, maxsplit=1)
    summary = parts[0].strip()
    descriptions: dict[str, str] = {}
    if len(parts) > 1:
        body = _SECTION_SPLIT.split(parts[1])[0]
        names = set(param_names)
        current: Optional[str] = None
        for raw in body.split("\n"):
            line = raw.strip()
            if not line:
                continue
            m = re.match(r"^(\w+):\s*(.*)$", line)
            if m and m.group(1) in names:
                current = m.group(1)
                descriptions[current] = m.group(2).strip()
            elif current:
                descriptions[current] = (descriptions[current] + " " + line).strip()
    return summary, descriptions


def tool(fn: Callable[..., str]) -> ToolSpec:
    """Build a provider-neutral ToolSpec from a plain function + docstring.

    Derives name (function name), description (docstring summary), and a JSON
    Schema for the arguments (signature types + Args: descriptions). Parameters
    without a default are `required`.
    """
    try:
        hints = typing.get_type_hints(fn)
    except Exception:  # pragma: no cover - defensive; fall back to raw annotations
        hints = getattr(fn, "__annotations__", {})
    sig = inspect.signature(fn)
    param_names = [p for p in sig.parameters if p != "self"]
    summary, param_docs = _parse_docstring(fn.__doc__, param_names)

    properties: dict[str, dict] = {}
    required: list[str] = []
    for pname in param_names:
        param = sig.parameters[pname]
        schema = _json_schema_for(hints.get(pname, str))
        if pname in param_docs:
            schema = {**schema, "description": param_docs[pname]}
        properties[pname] = schema
        if param.default is inspect.Parameter.empty:
            required.append(pname)

    input_schema: dict = {"type": "object", "properties": properties}
    if required:
        input_schema["required"] = required
    return ToolSpec(name=fn.__name__, description=summary, input_schema=input_schema, func=fn)


# --- tool serialization to provider wire formats -----------------------------


def to_anthropic_tool(spec: ToolSpec) -> dict:
    """Anthropic Messages API tool schema."""
    return {"name": spec.name, "description": spec.description, "input_schema": spec.input_schema}


# JSON-Schema keywords the Gemini function-declaration schema does not accept.
_GEMINI_DROP_KEYS = {"$schema", "title", "default", "additionalProperties", "examples"}


def _clean_gemini_schema(schema: dict) -> dict:
    out: dict = {}
    for k, v in schema.items():
        if k in _GEMINI_DROP_KEYS:
            continue
        if k == "properties" and isinstance(v, dict):
            out[k] = {pk: _clean_gemini_schema(pv) for pk, pv in v.items()}
        elif k == "items" and isinstance(v, dict):
            out[k] = _clean_gemini_schema(v)
        else:
            out[k] = v
    return out


def to_gemini_declaration(spec: ToolSpec) -> dict:
    """Gemini FunctionDeclaration kwargs (uses parameters_json_schema)."""
    return {
        "name": spec.name,
        "description": spec.description,
        "parameters_json_schema": _clean_gemini_schema(spec.input_schema),
    }


# --- the provider interface --------------------------------------------------


@runtime_checkable
class Provider(Protocol):
    name: str
    default_model: str
    default_side_model: str
    default_effort: str

    def check_configured(self) -> None:
        """Raise ProviderNotConfigured if this provider's API key is unset."""
        ...

    def stream_turn(
        self,
        *,
        model: str,
        system: str,
        messages: list[dict],
        tools: list[ToolSpec],
        max_tokens: int,
        effort: str,
        long_context: bool,
        on_text_delta: Callable[[str], None],
    ) -> TurnResult:
        """One streaming model call. Emits text via on_text_delta; returns the
        canonical assistant blocks, the tool calls to execute, usage, and a
        normalized stop_reason."""

    def complete(self, *, model: str, system: str, user_text: str, max_tokens: int) -> tuple[str, Usage]:
        """Non-agentic single-shot text completion (side jobs, parsing).
        Returns (text, usage)."""

    def price(self, model: str) -> tuple[float, float, float, float]:
        """($/MTok input, output, cache_read, cache_write)."""
