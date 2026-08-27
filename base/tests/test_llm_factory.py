import importlib

from langchain_core.language_models.chat_models import BaseChatModel


def test_get_llm_returns_base_chat_model(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key-for-construction-only")

    # Reload modules to pick up environment variable
    import agentbase.config
    importlib.reload(agentbase.config)
    import agentbase.llm.providers
    importlib.reload(agentbase.llm.providers)
    import agentbase.llm.factory
    importlib.reload(agentbase.llm.factory)

    from agentbase.llm.factory import get_llm

    llm = get_llm()

    assert isinstance(llm, BaseChatModel)


def test_get_llm_respects_model_override(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key-for-construction-only")

    # Reload modules to pick up environment variable
    import agentbase.config
    importlib.reload(agentbase.config)
    import agentbase.llm.providers
    importlib.reload(agentbase.llm.providers)
    import agentbase.llm.factory
    importlib.reload(agentbase.llm.factory)

    from agentbase.llm.factory import get_llm

    llm = get_llm(model="gemini-3.1-pro", temperature=0.0)

    assert llm.model == "models/gemini-3.1-pro" or llm.model == "gemini-3.1-pro"
    assert llm.temperature == 0.0
