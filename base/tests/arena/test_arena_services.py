import pytest
from fastapi.testclient import TestClient

from agentbase.arena.config import get_arena_settings


@pytest.fixture(autouse=True)
def _clear_cache():
    from agentbase.mocklender import state

    get_arena_settings.cache_clear()
    state._store = None
    yield
    get_arena_settings.cache_clear()
    state._store = None


def test_arena_health_reports_mode_and_kill_state(monkeypatch):
    monkeypatch.setenv("ARENA_LLM_MODE", "fake")
    from agentbase.arena.api.app import app

    body = TestClient(app).get("/healthz").json()
    assert body == {"status": "ok", "llm_mode": "fake", "killed": False}


def test_mock_lender_health_counts_seeded_accounts(monkeypatch, tmp_path):
    (tmp_path / "accounts.jsonl").write_text('{"account_id": "A-1"}\n{"account_id": "A-2"}\n\n', encoding="utf-8")
    monkeypatch.setenv("ARENA_DATA_DIR", str(tmp_path))
    from agentbase.mocklender.app import app

    assert TestClient(app).get("/healthz").json() == {"status": "ok", "accounts": 2}


def test_mock_lender_health_without_data_file(monkeypatch, tmp_path):
    monkeypatch.setenv("ARENA_DATA_DIR", str(tmp_path))
    from agentbase.mocklender.app import app
    from agentbase.mocklender.state import BUILTIN_ACCOUNTS

    assert TestClient(app).get("/healthz").json()["accounts"] == len(BUILTIN_ACCOUNTS) == 3


def test_agents_health_lists_version_directories(monkeypatch, tmp_path):
    for name in ("v0", "v1-improved"):
        (tmp_path / name).mkdir()
    (tmp_path / "not-a-version.txt").write_text("x", encoding="utf-8")
    monkeypatch.setenv("ARENA_AGENT_VERSIONS_DIR", str(tmp_path))
    from agentbase.agents_svc.app import app

    assert TestClient(app).get("/healthz").json() == {"status": "ok", "versions": ["v0", "v1-improved"]}
