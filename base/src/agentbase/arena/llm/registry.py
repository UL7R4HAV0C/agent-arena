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
        if not settings.role_base_url(role) or not settings.role_api_key(role):
            raise ArenaError(
                f"provider 'openai_compat' for role {role!r} needs a base URL (LLM_ROLE_{role.upper()}_BASE_URL or "
                f"OPENAI_COMPAT_BASE_URL) and a key (the env var named by LLM_ROLE_{role.upper()}_API_KEY_ENV or "
                "OPENAI_COMPAT_API_KEY)"
            )
        return OpenAICompatClient(role, settings.role_model(role))
    raise ArenaError(f"unknown LLM provider {provider!r} for role {role!r}")
