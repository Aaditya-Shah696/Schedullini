from __future__ import annotations

import pytest

from agentchat.providers import default_model_for
from agentchat.runner import AgentRunner, resolve_model_and_provider_name
from core.exceptions import ProviderNotConfigured


@pytest.mark.parametrize("server_provider", ["gemini", "anthropic"])
def test_claude_thread_model_routes_to_anthropic_regardless_of_server_default(settings, server_provider):
    settings.LLM_PROVIDER = server_provider
    settings.AGENT_MODEL = ""
    assert resolve_model_and_provider_name("claude-opus-4-8") == ("claude-opus-4-8", "anthropic")


@pytest.mark.parametrize("server_provider", ["gemini", "anthropic"])
def test_gemini_thread_model_routes_to_gemini_regardless_of_server_default(settings, server_provider):
    settings.LLM_PROVIDER = server_provider
    settings.AGENT_MODEL = ""
    assert resolve_model_and_provider_name("gemini-3-flash-preview") == ("gemini-3-flash-preview", "gemini")


@pytest.mark.parametrize("server_provider", ["gemini", "anthropic"])
def test_no_thread_model_uses_server_provider_default(settings, server_provider):
    settings.LLM_PROVIDER = server_provider
    settings.AGENT_MODEL = ""
    assert resolve_model_and_provider_name("") == (default_model_for(server_provider), server_provider)


def test_agent_model_setting_routes_by_its_own_prefix(settings):
    settings.LLM_PROVIDER = "gemini"
    settings.AGENT_MODEL = "claude-opus-4-8"
    assert resolve_model_and_provider_name("") == ("claude-opus-4-8", "anthropic")


def test_thread_model_wins_over_agent_model_setting(settings):
    settings.LLM_PROVIDER = "gemini"
    settings.AGENT_MODEL = "gemini-3-flash-preview"
    assert resolve_model_and_provider_name("claude-opus-4-8") == ("claude-opus-4-8", "anthropic")


def test_unknown_model_id_falls_back_to_server_provider(settings):
    settings.LLM_PROVIDER = "anthropic"
    settings.AGENT_MODEL = ""
    assert resolve_model_and_provider_name("some-alias") == ("some-alias", "anthropic")


def test_default_model_for_matches_provider_class_defaults():
    from agentchat.providers.anthropic import AnthropicProvider
    from agentchat.providers.gemini import GeminiProvider

    assert default_model_for("anthropic") == AnthropicProvider.default_model
    assert default_model_for("gemini") == GeminiProvider.default_model


def test_default_model_for_unknown_provider_fails_loudly():
    with pytest.raises(ProviderNotConfigured):
        default_model_for("openai")


class _ProviderIdentity:
    def __init__(self, name: str, default_side_model: str):
        self.name = name
        self.default_side_model = default_side_model


def test_side_model_setting_ignored_when_it_belongs_to_another_provider(settings):
    settings.LLM_PROVIDER = "gemini"
    settings.AGENT_SIDE_MODEL = "gemini-3-flash-preview"
    runner = AgentRunner.__new__(AgentRunner)
    anthropic_like = _ProviderIdentity("anthropic", "claude-haiku-4-5")
    assert runner._side_model(anthropic_like) == "claude-haiku-4-5"


def test_side_model_setting_used_when_it_matches_provider(settings):
    settings.AGENT_SIDE_MODEL = "claude-haiku-4-5"
    runner = AgentRunner.__new__(AgentRunner)
    anthropic_like = _ProviderIdentity("anthropic", "claude-something-else")
    assert runner._side_model(anthropic_like) == "claude-haiku-4-5"
