"""Isolate arena tests from the developer's real environment.

`.env` sets provider, model, host and key variables for live runs, and it reaches the settings two ways: as
process environment variables (docker compose env_file) and as the file itself (pydantic env_file=".env").
Tests assert defaults and set their own values with monkeypatch, so both paths are disabled for every test:
each ArenaSettings field's environment variable is cleared, the env file is switched off, and the cached
settings are reset around the test.
"""

import pytest

from agentbase.arena.config import ArenaSettings, get_arena_settings


@pytest.fixture(autouse=True)
def _isolate_arena_env(monkeypatch):
    for name in ArenaSettings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
    monkeypatch.setitem(ArenaSettings.model_config, "env_file", None)
    get_arena_settings.cache_clear()
    yield
    get_arena_settings.cache_clear()
