"""Google Gemini provider adapter (the default provider).

Translates the canonical Anthropic-shaped block format to and from Gemini's
`Content`/`Part` wire format, drives a manual function-calling loop (Gemini's
automatic function calling is DISABLED — AgentRunner owns tool execution), and
maps effort onto Gemini's thinking controls (`thinking_level` for 3.x,
`thinking_budget` for 2.5). Always persists canonical, so a thread started under
Gemini still replays under Anthropic and vice-versa.

Key translation facts:
  - roles: canonical "assistant" -> Gemini "model"; "user" -> "user".
  - canonical tool_use  -> Part.from_function_call(name, args).
  - canonical tool_result stores only tool_use_id + content, so we recover the
    function NAME from the preceding tool_use blocks (Gemini keys responses by
    name) -> Part.from_function_response(name, response).
  - Anthropic-origin thinking blocks (possible after a provider switch) are
    skipped on the way out.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import uuid as uuid_mod
from collections.abc import Callable

import httpx
import httpx2
from django.conf import settings
from google import genai
from google.genai import errors as genai_errors
from google.genai import types

from core.exceptions import ProviderNotConfigured

from .base import (
    ProviderAPIError,
    ToolCall,
    ToolSpec,
    TurnResult,
    Usage,
    retry_transient,
    to_gemini_declaration,
)

log = logging.getLogger(__name__)

# The SDK lets connection and timeout errors escape unwrapped, from httpx or
# httpx2 depending on its version. The two hierarchies are unrelated.
TRANSPORT_ERRORS = (httpx.HTTPError, httpx2.HTTPError)

# $/MTok estimates (adjust as pricing moves). 2.5 entries kept for old keys;
# new keys 404 on them. Cache hits bill ~0.25x input; no cache-write charge.
def _with_cache_rates(input_price: float, output_price: float) -> tuple[float, float, float, float]:
    return (input_price, output_price, input_price * 0.25, 0.0)


PRICES = {
    "gemini-2.5-pro": _with_cache_rates(1.25, 10.0),
    "gemini-2.5-flash": _with_cache_rates(0.30, 2.50),
    "gemini-2.5-flash-lite": _with_cache_rates(0.10, 0.40),
    "gemini-3-pro-preview": _with_cache_rates(2.0, 12.0),
    "gemini-3.1-pro-preview": _with_cache_rates(2.0, 12.0),
    "gemini-3-flash-preview": _with_cache_rates(0.50, 3.0),
    "gemini-3.1-flash-lite": _with_cache_rates(0.15, 0.60),
}


_TRANSIENT_CODES = {500, 502, 503, 504}


def _is_retryable(e: Exception) -> bool:
    """True for retryable 429s (RPM/TPM limits) and transient 5xx. A per-day
    quota can't be waited out in-process, so that returns False and raises
    immediately."""
    if not isinstance(e, genai_errors.APIError):
        return False
    code = getattr(e, "code", None)
    if code in _TRANSIENT_CODES:
        return True
    if code != 429:
        return False
    text = str(getattr(e, "message", "") or e).lower()
    return not ("perday" in text.replace(" ", "") or "per day" in text or "requestsperday" in text.replace(" ", ""))


class GeminiProvider:
    name = "gemini"
    # gemini-3-flash-preview: free-tier friendly. Use gemini-3.1-pro-preview
    # on a paid key for the flagship model.
    default_model = "gemini-3-flash-preview"
    default_side_model = "gemini-3-flash-preview"
    default_effort = "high"

    def __init__(self) -> None:
        self._client: genai.Client | None = None

    # -- configuration ---------------------------------------------------------

    def check_configured(self) -> None:
        if not settings.GEMINI_API_KEY:
            raise ProviderNotConfigured(
                "GEMINI_API_KEY (or GOOGLE_API_KEY) is not configured; the agent cannot run "
                "(and will not be mocked)"
            )

    def client(self) -> genai.Client:
        self.check_configured()
        if self._client is None:
            # vertexai=False forces API-key auth; stray ADC creds otherwise cause 401s.
            key = settings.GEMINI_API_KEY
            log.info("building Gemini client: api_key len=%d, ADC=%s", len(key),
                     bool(os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")))
            self._client = genai.Client(api_key=key, vertexai=False)
        return self._client

    def price(self, model: str) -> tuple[float, float, float, float]:
        return PRICES.get(model, PRICES.get(self.default_model, (0.0, 0.0, 0.0, 0.0)))

    # -- outbound translation (canonical -> Gemini) ----------------------------

    def _to_contents(self, messages: list[dict]) -> list[types.Content]:
        # tool_use_id -> function name, so tool_result blocks become named
        # function responses.
        id_to_name: dict[str, str] = {}
        for m in messages:
            for block in m.get("content", []):
                if block.get("type") == "tool_use":
                    id_to_name[block.get("id")] = block.get("name")

        contents: list[types.Content] = []
        for m in messages:
            role = "model" if m.get("role") == "assistant" else "user"
            parts = self._to_parts(m.get("content", []), id_to_name)
            if parts:
                contents.append(types.Content(role=role, parts=parts))
        return contents

    def _to_parts(self, blocks: list[dict], id_to_name: dict[str, str]) -> list[types.Part]:
        parts: list[types.Part] = []
        for block in blocks:
            btype = block.get("type")
            if btype == "text":
                text = block.get("text") or ""
                if text.strip():
                    kwargs = {"text": text}
                    self._attach_signature(kwargs, block)
                    parts.append(types.Part(**kwargs))
            elif btype == "tool_use":
                # Gemini 3 requires thought_signature echoed back or the next request 400s.
                kwargs = {
                    "function_call": self._function_call(name=block.get("name"), args=block.get("input") or {}, call_id=block.get("id"))
                }
                self._attach_signature(kwargs, block)
                parts.append(types.Part(**kwargs))
            elif btype == "tool_result":
                tool_use_id = block.get("tool_use_id")
                name = id_to_name.get(tool_use_id, "tool")
                parts.append(
                    types.Part(
                        function_response=self._function_response(
                            name=name, response=self._response_dict(block.get("content")), call_id=tool_use_id
                        )
                    )
                )
            # thinking / redacted_thinking / unknown blocks: skip (not portable).
        return parts

    @staticmethod
    def _function_call(name: str, args: dict, call_id: str | None) -> types.FunctionCall:
        # id disambiguates parallel calls to the same tool; falls back if the SDK predates it.
        if call_id:
            try:
                return types.FunctionCall(id=call_id, name=name, args=args)
            except TypeError:
                pass
        return types.FunctionCall(name=name, args=args)

    @staticmethod
    def _function_response(name: str, response: dict, call_id: str | None) -> types.FunctionResponse:
        if call_id:
            try:
                return types.FunctionResponse(id=call_id, name=name, response=response)
            except TypeError:
                pass
        return types.FunctionResponse(name=name, response=response)

    @staticmethod
    def _attach_signature(kwargs: dict, block: dict) -> None:
        """A Part carries at most one thought_signature; when the canonical
        block stores several, echo back the most recent. A bare string is
        accepted for rows persisted before this became a list."""
        sig = block.get("thought_signature")
        if isinstance(sig, list):
            sig = sig[-1] if sig else None
        if sig:
            kwargs["thought_signature"] = base64.b64decode(sig)

    @staticmethod
    def _response_dict(content) -> dict:
        """Gemini function responses must be JSON objects. Tool outputs are JSON
        strings (usually objects); parse when possible, else wrap."""
        if isinstance(content, dict):
            return content
        if isinstance(content, str):
            try:
                parsed = json.loads(content)
                return parsed if isinstance(parsed, dict) else {"result": parsed}
            except (json.JSONDecodeError, ValueError):
                return {"content": content}
        return {"content": content}

    def _thinking(self, model: str, effort: str) -> types.ThinkingConfig:
        eff = effort if effort in ("low", "medium", "high") else "high"
        if model.startswith("gemini-3"):
            return types.ThinkingConfig(thinking_level=eff)
        budget = {"low": 1024, "medium": 8192, "high": -1}[eff]  # -1 = dynamic
        return types.ThinkingConfig(thinking_budget=budget)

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
        long_context: bool,  # Gemini caches implicitly; no explicit editing needed
        on_text_delta: Callable[[str], None],
    ) -> TurnResult:
        client = self.client()
        declarations = [types.FunctionDeclaration(**to_gemini_declaration(t)) for t in tools]
        config = types.GenerateContentConfig(
            system_instruction=system,
            tools=[types.Tool(function_declarations=declarations)] if declarations else None,
            max_output_tokens=max_tokens,
            thinking_config=self._thinking(model, effort),
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )
        contents = self._to_contents(messages)

        state: dict = {"text": "", "text_sigs": [], "calls": [], "finish": None, "usage": None, "emitted": False}

        def _consume() -> None:
            # Reset per attempt so a pre-stream 429 retry starts clean.
            state.update(text="", text_sigs=[], calls=[], finish=None, usage=None)
            for chunk in client.models.generate_content_stream(model=model, contents=contents, config=config):
                for cand in getattr(chunk, "candidates", None) or []:
                    content = getattr(cand, "content", None)
                    for part in (getattr(content, "parts", None) or []):
                        if getattr(part, "thought", False):
                            continue  # thinking summary — not visible output
                        sig = getattr(part, "thought_signature", None)
                        ptext = getattr(part, "text", None)
                        if ptext:
                            state["text"] += ptext
                            if sig:
                                # Keep every text-part signature — one turn can have several.
                                state["text_sigs"].append(sig)
                            state["emitted"] = True
                            on_text_delta(ptext)
                        fc = getattr(part, "function_call", None)
                        if fc is not None:
                            # Gemini 3 requires this signature echoed back next turn.
                            state["calls"].append((fc, sig))
                    if getattr(cand, "finish_reason", None):
                        state["finish"] = cand.finish_reason
                if getattr(chunk, "usage_metadata", None):
                    state["usage"] = chunk.usage_metadata

        try:
            # Retry only before anything has streamed, to avoid double-emitting.
            retry_transient(_consume, _is_retryable, can_retry=lambda: not state["emitted"])
        except genai_errors.APIError as e:
            raise ProviderAPIError(f"gemini API error: {getattr(e, 'message', e)}", getattr(e, "code", None)) from e
        except TRANSPORT_ERRORS as e:
            raise ProviderAPIError(f"gemini network error: {e}") from e

        text_acc = state["text"]
        function_calls = state["calls"]
        finish_reason = state["finish"]
        usage_meta = state["usage"]

        assistant_blocks: list[dict] = []
        if text_acc.strip():
            block = {"type": "text", "text": text_acc}
            if state["text_sigs"]:
                # List because one merged block can span several signed parts.
                block["thought_signature"] = [base64.b64encode(s).decode() for s in state["text_sigs"]]
            assistant_blocks.append(block)
        tool_calls: list[ToolCall] = []
        for fc, sig in function_calls:
            call_id = getattr(fc, "id", None) or f"call_{uuid_mod.uuid4().hex[:12]}"
            args = dict(getattr(fc, "args", None) or {})
            block = {"type": "tool_use", "id": call_id, "name": fc.name, "input": args}
            if sig:
                # Persist the signature (base64) so replay can echo it back.
                block["thought_signature"] = base64.b64encode(sig).decode()
            assistant_blocks.append(block)
            tool_calls.append(ToolCall(id=call_id, name=fc.name, input=args))

        return TurnResult(
            assistant_blocks=assistant_blocks,
            tool_calls=tool_calls,
            usage=self._usage(usage_meta),
            stop_reason=self._stop_reason(finish_reason, bool(tool_calls)),
        )

    @staticmethod
    def _usage(meta) -> Usage:
        if meta is None:
            return Usage()
        out = (getattr(meta, "candidates_token_count", 0) or 0) + (getattr(meta, "thoughts_token_count", 0) or 0)
        prompt = getattr(meta, "prompt_token_count", 0) or 0
        cache_read = getattr(meta, "cached_content_token_count", 0) or 0
        return Usage(
            # prompt_token_count includes cache hits (unlike Anthropic) — subtract to avoid double-billing.
            input_tokens=max(0, prompt - cache_read),
            output_tokens=out,
            cache_read=cache_read,
            cache_write=0,
        )

    @staticmethod
    def _stop_reason(finish_reason, has_tool_calls: bool) -> str:
        if has_tool_calls:
            return "tool_use"
        name = getattr(finish_reason, "name", None) or str(finish_reason or "")
        return {"STOP": "end_turn", "MAX_TOKENS": "max_tokens"}.get(name, name.lower() or "end_turn")

    # -- side jobs -------------------------------------------------------------

    def complete(self, *, model: str, system: str, user_text: str, max_tokens: int) -> tuple[str, Usage]:
        client = self.client()

        def _call():
            return client.models.generate_content(
                model=model,
                contents=user_text,
                config=types.GenerateContentConfig(
                    system_instruction=system,
                    max_output_tokens=max_tokens,
                    automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
                ),
            )

        try:
            resp = retry_transient(_call, _is_retryable)
        except genai_errors.APIError as e:
            raise ProviderAPIError(f"gemini API error: {getattr(e, 'message', e)}", getattr(e, "code", None)) from e
        except TRANSPORT_ERRORS as e:
            raise ProviderAPIError(f"gemini network error: {e}") from e
        return resp.text or "", self._usage(getattr(resp, "usage_metadata", None))
