"""Isolate arena tests from the developer's real environment.

`.env` (loaded into the containers) sets provider, model, host and key variables for live runs. Tests assert
defaults and set their own values with monkeypatch, so every ArenaSettings field's environment variable is
cleared before each test and the cached settings are reset around it.
"""

import pytest

from agentbase.arena.config import ArenaSettings, get_arena_settings


@pytest.fixture(autouse=True)
def _isolate_arena_env(monkeypatch):
    for name in ArenaSettings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
    get_arena_settings.cache_clear()
    yield
    get_arena_settings.cache_clear()
