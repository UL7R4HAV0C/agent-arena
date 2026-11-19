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


@pytest.fixture(autouse=True)
def _isolate_armsrace_store(request):
    """Arms-race tests assume an empty store; live loops fill it. Blank it for them and put the real value back after."""
    if request.module.__name__.rsplit(".", 1)[-1] not in {"test_arena_coach", "test_arena_routes_metrics"}:
        yield
        return
    from sqlalchemy import text

    from agentbase.db.session import SessionLocal

    try:
        with SessionLocal() as s:
            saved = s.execute(text("select value from arena_kv where key='armsrace'")).scalar()
            s.execute(text("delete from arena_kv where key='armsrace'"))
            s.commit()
    except Exception:  # noqa: BLE001 - no database: those tests skip themselves
        yield
        return
    try:
        yield
    finally:
        with SessionLocal() as s:
            s.execute(text("delete from arena_kv where key='armsrace'"))
            if saved is not None:
                s.execute(text("insert into arena_kv(key, value) values ('armsrace', :v)"), {"v": saved})
            s.commit()
