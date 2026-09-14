"""Anthropic provider adapter.

Handles Anthropic-specific behavior: prompt-caching breakpoints
(`cache_control`), adaptive `thinking`, effort via `output_config`, and
long-context editing via the `context-management` beta.

Canonical format is Anthropic's block shape, so translation here is nearly
a passthrough — cache_control is added to the system prompt and the last
block of the newest turn.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

import anthropic
from django.conf import settings

from core.exceptions import ProviderNotConfigured

from .base import (
    ProviderAPIError,
    ToolCall,
    ToolSpec,
    TurnResult,
    Usage,
    retry_transient,
    to_anthropic_tool,
)

log = logging.getLogger(__name__)


_TRANSIENT_STATUS_CODES = {429, 500, 502, 503, 504}


def _is_retryable(e: Exception) -> bool:
    """429 (rate limit) and transient 5xx are retryable."""
    return isinstance(e, anthropic.RateLimitError) or (
        isinstance(e, anthropic.APIStatusError) and e.status_code in _TRANSIENT_STATUS_CODES
    )

# $/MTok. Cache write = 1.25x input rate, cache read = 0.1x — per Anthropic's
# published prompt-caching ratios (docs.anthropic.com/en/docs/build-with-claude/prompt-caching).
def _with_cache_rates(input_price: float, output_price: float) -> tuple[float, float, float, float]:
    return (input_price, output_price, input_price * 0.1, input_price * 1.25)


PRICES = {
    "claude-opus-4-8": _with_cache_rates(5.0, 25.0),
    "claude-sonnet-5": _with_cache_rates(3.0, 15.0),
    "claude-haiku-4-5": _with_cache_rates(1.0, 5.0),
}

_EPHEMERAL = {"type": "ephemeral"}


class AnthropicProvider:
    name = "anthropic"
    default_model = "claude-opus-4-8"
    default_side_model = "claude-haiku-4-5"
    default_effort = "high"

    def __init__(self) -> None:
        self._client: anthropic.Anthropic | None = None

    # -- configuration ---------------------------------------------------------

    def check_configured(self) -> None:
        if not settings.ANTHROPIC_API_KEY:
            raise ProviderNotConfigured(
                "ANTHROPIC_API_KEY is not configured; the agent cannot run (and will not be mocked)"
            )

    def client(self) -> anthropic.Anthropic:
        self.check_configured()
        if self._client is None:
            self._client = anthropic.Anthropic(api_key=settings.ANTHROPIC_API_KEY)
        return self._client

    def price(self, model: str) -> tuple[float, float, float, float]:
        return PRICES.get(model, PRICES.get(self.default_model, (0.0, 0.0, 0.0, 0.0)))

    # -- outbound translation --------------------------------------------------

    def _system_blocks(self, system: str) -> list[dict]:
        # Frozen prefix, cache breakpoint on the last block.
        return [{"type": "text", "text": system, "cache_control": _EPHEMERAL}]

    def _outbound_messages(self, messages: list[dict]) -> list[dict]:
        """Canonical messages -> Anthropic messages. Near-identity; strips any
        provider-specific annotations (e.g. a Gemini `thought_signature` left on
        a block by a thread that switched providers) and adds a cache breakpoint
        on the last block of the newest turn."""
        out = []
        for m in messages:
            content = m.get("content")
            if isinstance(content, list):
                content = [{k: v for k, v in b.items() if k != "thought_signature"} for b in content]
            out.append({**m, "content": content})
        if out:
            last_content = out[-1]["content"]
            if isinstance(last_content, list) and last_content:
                last_content[-1] = {**last_content[-1], "cache_control": _EPHEMERAL}
        return out

    # -- the one model call ----------------------------------------------------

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
        client = self.client()
        kwargs: dict = {
            "model": model,
            "max_tokens": max_tokens,
            "system": self._system_blocks(system),
            "messages": self._outbound_messages(messages),
            "tools": [to_anthropic_tool(t) for t in tools],
            "thinking": {"type": "adaptive"},
            "output_config": {"effort": effort},
        }
        if long_context:
            kwargs["betas"] = ["context-management-2025-06-27"]
            kwargs["context_management"] = {"edits": [{"type": "clear_tool_uses_20250919"}]}

        emitted = {"any": False}

        def _delta(text: str) -> None:
            emitted["any"] = True
            on_text_delta(text)

        def _run() -> object:
            return self._run_stream(client, kwargs, _delta)

        try:
            # Retry only before any token has streamed, to avoid double-emitting.
            message = retry_transient(_run, _is_retryable, can_retry=lambda: not emitted["any"])
        except TypeError:
            # Older SDK may reject any of these kwargs — drop all four and retry.
            for key in ("betas", "context_management", "output_config", "thinking"):
                kwargs.pop(key, None)
            message = self._run_stream(client, kwargs, _delta)
        except anthropic.APIStatusError as e:
            raise ProviderAPIError(f"anthropic API error ({e.status_code})", e.status_code) from e
        except anthropic.APIError as e:  # network/timeout/etc.
            raise ProviderAPIError(f"anthropic API error: {e}") from e

        blocks = [self._dump(b) for b in message.content]
        tool_calls = [
            ToolCall(id=b.get("id"), name=b.get("name"), input=b.get("input") or {})
            for b in blocks
            if b.get("type") == "tool_use"
        ]
        u = message.usage
        usage = Usage(
            input_tokens=u.input_tokens or 0,
            output_tokens=u.output_tokens or 0,
            cache_read=getattr(u, "cache_read_input_tokens", 0) or 0,
            cache_write=getattr(u, "cache_creation_input_tokens", 0) or 0,
        )
        return TurnResult(
            assistant_blocks=blocks,
            tool_calls=tool_calls,
            usage=usage,
            stop_reason=message.stop_reason or "end_turn",
        )

    def _run_stream(self, client, kwargs, on_text_delta):
        with client.beta.messages.stream(**kwargs) as stream:
            for event in stream:
                if event.type == "content_block_delta" and getattr(event.delta, "type", "") == "text_delta":
                    on_text_delta(event.delta.text)
            return stream.get_final_message()

    @staticmethod
    def _dump(block) -> dict:
        if hasattr(block, "model_dump"):
            d = block.model_dump(exclude_none=True)
        elif isinstance(block, dict):
            d = dict(block)
        else:  # pragma: no cover - defensive
            d = {"type": "text", "text": str(block)}
        d.pop("cache_control", None)
        return d

    # -- side jobs -------------------------------------------------------------

    def complete(self, *, model: str, system: str, user_text: str, max_tokens: int) -> tuple[str, Usage]:
        client = self.client()

        def _call():
            return client.messages.create(
                model=model,
                max_tokens=max_tokens,
                system=system,
                messages=[{"role": "user", "content": user_text}],
            )

        try:
            resp = retry_transient(_call, _is_retryable)
        except anthropic.APIStatusError as e:
            raise ProviderAPIError(f"anthropic API error ({e.status_code})", e.status_code) from e
        # First text block, not content[0] — a thinking block may precede it.
        text = next((b.text for b in resp.content if getattr(b, "type", None) == "text"), "")
        u = resp.usage
        usage = Usage(
            input_tokens=u.input_tokens or 0,
            output_tokens=u.output_tokens or 0,
            cache_read=getattr(u, "cache_read_input_tokens", 0) or 0,
            cache_write=getattr(u, "cache_creation_input_tokens", 0) or 0,
        )
        return text, usage
