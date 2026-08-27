import os

from agentbase.config import Settings


def test_settings_reads_env_vars(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-123")
    monkeypatch.setenv("AGENT_LLM_MODEL", "gemini-3.1-pro")

    s = Settings()

    assert s.gemini_api_key == "test-key-123"
    assert s.agent_llm_model == "gemini-3.1-pro"


def test_settings_has_sane_defaults():
    s = Settings(_env_file=None)

    assert s.agent_llm_model == "gemini-3.1-flash"
    assert "agentbase" in s.database_url
