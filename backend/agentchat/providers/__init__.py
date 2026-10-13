"""Provider abstraction (model-agnostic agent core).

Each concrete provider (Anthropic, Gemini) translates the canonical
message/tool format to and from its own wire format. Provider choice is
server-side (`settings.LLM_PROVIDER`), never user-facing — defaults to Gemini.

House rule: a missing key for the selected provider raises
`ProviderNotConfigured` loudly; never mocked.
"""

from __future__ import annotations

from functools import cache

from django.conf import settings

from core.exceptions import ProviderNotConfigured

from .base import (
    Provider,
    ToolCall,
    ToolSpec,
    TurnResult,
    Usage,
    cancelled_tool_results,
    extract_text,
    strip_cache_control,
    text_block,
    tool,
    tool_result_block,
)

__all__ = [
    "Provider",
    "ToolCall",
    "ToolSpec",
    "TurnResult",
    "Usage",
    "cancelled_tool_results",
    "default_model_for",
    "extract_text",
    "get_provider",
    "infer_provider",
    "provider_for_model",
    "strip_cache_control",
    "text_block",
    "tool",
    "tool_result_block",
]


def _provider_class(name: str) -> type[Provider]:
    if name == "anthropic":
        from .anthropic import AnthropicProvider

        return AnthropicProvider
    if name == "gemini":
        from .gemini import GeminiProvider

        return GeminiProvider
    raise ProviderNotConfigured(
        f"unknown LLM_PROVIDER {name!r}; supported providers: anthropic, gemini"
    )


def _build(name: str) -> Provider:
    return _provider_class(name)()


def default_model_for(name: str) -> str:
    return _provider_class(name).default_model


@cache
def _cached(name: str) -> Provider:
    provider = _build(name)
    provider.check_configured()  # loud failure at first use if the key is missing
    return provider


def get_provider(name: str | None = None) -> Provider:
    """The provider selected by settings.LLM_PROVIDER (or an explicit name).

    Cached per name so the SDK client is built once per process. Raises
    ProviderNotConfigured if the provider is unknown or its key is unset.
    """
    return _cached(name or settings.LLM_PROVIDER)


def infer_provider(model: str) -> str:
    """Map a model id to its provider name by prefix."""
    m = (model or "").lower()
    if m.startswith("claude"):
        return "anthropic"
    if m.startswith("gemini"):
        return "gemini"
    # Fall back to the server default; keeps unknown/aliased ids working.
    return settings.LLM_PROVIDER


def provider_for_model(model: str) -> Provider:
    """The configured Provider instance that serves `model`."""
    return get_provider(infer_provider(model))
