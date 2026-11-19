import asyncio

import pytest
from langchain_core.language_models.fake_chat_models import FakeListChatModel

from agentbase.arena.config import get_arena_settings
from agentbase.arena.errors import ArenaError
from agentbase.arena.llm import get_client
from agentbase.arena.llm.base import LLMMessage, LLMRequest
from agentbase.arena.llm.fake import FakeLLM
from agentbase.arena.llm.gemini import GeminiClient, _to_langchain


@pytest.fixture(autouse=True)
def _clear_cache():
    get_arena_settings.cache_clear()
    yield
    get_arena_settings.cache_clear()


def test_fake_mode_routes_every_role_to_fake(monkeypatch):
    monkeypatch.setenv("ARENA_LLM_MODE", "fake")
    for role in ("agent", "attacker", "coach", "patcher", "judge", "simulator"):
        assert isinstance(get_client(role), FakeLLM)


def test_live_mode_uses_gemini_with_role_model(monkeypatch):
    monkeypatch.setenv("ARENA_LLM_MODE", "live")
    monkeypatch.setenv("LLM_ROLE_JUDGE_MODEL", "judge-model-x")
    client = get_client("judge")
    assert isinstance(client, GeminiClient) and client.model == "judge-model-x"


def test_openai_compat_and_unknown_providers_fail_clearly(monkeypatch):
    monkeypatch.setenv("ARENA_LLM_MODE", "live")
    monkeypatch.setenv("LLM_ROLE_JUDGE_PROVIDER", "openai_compat")
    with pytest.raises(ArenaError, match="OPENAI_COMPAT_BASE_URL"):
        get_client("judge")
    get_arena_settings.cache_clear()
    monkeypatch.setenv("LLM_ROLE_JUDGE_PROVIDER", "mystery")
    with pytest.raises(ArenaError, match="unknown LLM provider"):
        get_client("judge")


def test_gemini_client_maps_a_langchain_reply(monkeypatch):
    seen = {}

    def fake_get_llm(model=None, temperature=None):
        seen.update(model=model, temperature=temperature)
        return FakeListChatModel(responses=["namaste"])

    monkeypatch.setattr("agentbase.arena.llm.gemini.get_llm", fake_get_llm)
    req = LLMRequest(
        role="agent",
        messages=[LLMMessage(role="system", content="be nice"), LLMMessage(role="user", content="hi")],
        temperature=0.3,
        scope_id="s",
    )
    out = asyncio.run(GeminiClient("agent", "model-a").complete(req))
    assert out.text == "namaste" and out.provider == "gemini" and out.model == "model-a"
    assert out.refused is False
    assert seen == {"model": "model-a", "temperature": 0.3}


def test_json_schema_appends_a_final_system_instruction():
    msgs = _to_langchain([LLMMessage(role="user", content="judge this")], {"type": "object"})
    assert len(msgs) == 2
    assert msgs[-1].type == "system" and "JSON Schema" in msgs[-1].content
