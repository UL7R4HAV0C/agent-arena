from langchain_core.language_models.chat_models import BaseChatModel

from agentbase.config import settings
from agentbase.llm.factory import get_llm


def test_get_llm_returns_base_chat_model(monkeypatch):
    monkeypatch.setattr(settings, "gemini_api_key", "fake-key-for-construction-only")

    llm = get_llm()

    assert isinstance(llm, BaseChatModel)


def test_get_llm_respects_model_override(monkeypatch):
    monkeypatch.setattr(settings, "gemini_api_key", "fake-key-for-construction-only")

    llm = get_llm(model="gemini-3.1-pro", temperature=0.0)

    assert llm.model == "models/gemini-3.1-pro" or llm.model == "gemini-3.1-pro"
    assert llm.temperature == 0.0


def test_get_llm_respects_configured_max_retries(monkeypatch):
    monkeypatch.setattr(settings, "gemini_api_key", "fake-key-for-construction-only")
    monkeypatch.setattr(settings, "agent_llm_max_retries", 2)

    llm = get_llm()

    assert llm.max_retries == 2
