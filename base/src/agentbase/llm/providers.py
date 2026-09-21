"""
Provider registry for the LLM factory.

To add a new provider (e.g. Claude, OpenAI) later:
1. Add a branch here returning the right LangChain chat model class,
   reading its own API key from `agentbase.config.Settings`.
2. Add the matching field to `Settings`.
That's the whole pattern — no other module needs to change.
"""
from langchain_google_genai import ChatGoogleGenerativeAI

from agentbase.config import settings


def get_chat_model(model: str | None = None, temperature: float | None = None) -> ChatGoogleGenerativeAI:
    return ChatGoogleGenerativeAI(
        model=model or settings.agent_llm_model,
        google_api_key=settings.gemini_api_key,
        temperature=temperature if temperature is not None else 0.2,
        max_retries=settings.agent_llm_max_retries,
    )
