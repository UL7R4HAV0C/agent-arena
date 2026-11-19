"""Per-role LLM client lookup. `ARENA_LLM_MODE=fake` routes every role to the deterministic FakeLLM."""

from __future__ import annotations

from agentbase.arena.config import get_arena_settings
from agentbase.arena.errors import ArenaError
from agentbase.arena.llm.base import LLMClient, LLMRole
from agentbase.arena.llm.budget import GuardedClient
from agentbase.arena.llm.fake import FakeLLM
from agentbase.arena.llm.gemini import GeminiClient
from agentbase.arena.llm.openai_compat import OpenAICompatClient


def get_client(role: LLMRole) -> LLMClient:
    """Every client is wrapped in the budget guard; nothing calls a provider unguarded."""
    return GuardedClient(_provider_client(role), role)  # type: ignore[return-value]


def _provider_client(role: LLMRole) -> LLMClient:
    settings = get_arena_settings()
    if settings.arena_llm_mode == "fake":
        return FakeLLM(role)
    provider = settings.role_provider(role)
    if provider == "gemini":
        return GeminiClient(role, settings.role_model(role))
    if provider == "openai_compat":
        if not settings.openai_compat_base_url.strip() or not settings.openai_compat_api_key.strip():
            raise ArenaError(
                f"provider 'openai_compat' for role {role!r} needs OPENAI_COMPAT_BASE_URL and OPENAI_COMPAT_API_KEY"
            )
        return OpenAICompatClient(role, settings.role_model(role))
    raise ArenaError(f"unknown LLM provider {provider!r} for role {role!r}")
