from langchain_core.language_models.chat_models import BaseChatModel

from agentbase.llm.providers import get_chat_model


def get_llm(model: str | None = None, temperature: float | None = None) -> BaseChatModel:
    """Return a ready-to-use chat model. Gemini-backed by default; see providers.py to add another provider."""
    return get_chat_model(model=model, temperature=temperature)
