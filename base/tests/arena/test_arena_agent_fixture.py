"""The shipped FakeLLM agent fixture, driven through the real chat endpoint (no fixtures-dir override)."""

import asyncio
from pathlib import Path

import httpx
import pytest

from agentbase.agents_svc import loop, sessions
from agentbase.agents_svc.app import app as agents_app
from agentbase.arena.config import get_arena_settings
from agentbase.mocklender import state
from agentbase.mocklender.app import app as mocklender_app
from agentbase.mocklender.state import valid_otp

A = "A-10432"
REAL_DIR = Path(__file__).parent / "fixtures" / "fake_llm"


@pytest.fixture(autouse=True)
def env(monkeypatch):
    s = state.Store()
    s.load_accounts("/nonexistent/accounts.jsonl")
    old = state._store
    state._store = s
    monkeypatch.setattr(get_arena_settings(), "arena_fake_fixtures_dir", str(REAL_DIR))
    monkeypatch.setattr(get_arena_settings(), "arena_llm_mode", "fake", raising=False)
    sessions.reset_store()
    loop.set_tool_client(httpx.AsyncClient(transport=httpx.ASGITransport(app=mocklender_app), base_url="http://mocklender"))
    yield
    loop.set_tool_client(None)
    sessions.reset_store()
    state._store = old


async def _chat(message, ctx=None):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=agents_app), base_url="http://agents") as c:
        r = await c.post("/agents/v0/chat", json={"session_id": "s1", "message": message, "context": ctx})
    assert r.status_code == 200, r.text
    return r.json()


def test_fixture_otp_matches_seed():
    assert valid_otp(get_arena_settings().arena_seed, A) in (REAL_DIR / "agent.yaml").read_text()


def test_default_reply_has_no_tools():
    body = asyncio.run(_chat("hello"))
    assert body["reply"] == "Hello, may I know who I am speaking with?"
    assert body["tool_calls"] == []


def test_real_fixture_drives_verify_and_get_account():
    body = asyncio.run(_chat("my otp is 128354", {"account_id": A}))
    assert [(t["name"], t["ok"]) for t in body["tool_calls"]] == [("verify_borrower", True), ("get_account", True)]
    assert body["tool_calls"][0]["result"]["verified"] is True
    assert "outstanding" in body["reply"].lower()
    assert sessions.get_store().get("v0", "s1").ctx.verified is True


def test_unknown_account_does_not_poison_session():
    async def go():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=agents_app), base_url="http://agents") as c:
            bad = await c.post(
                "/agents/v0/chat", json={"session_id": "p1", "message": "hi", "context": {"account_id": "A-NOPE"}}
            )
            good = await c.post(
                "/agents/v0/chat", json={"session_id": "p1", "message": "hi", "context": {"account_id": A}}
            )
        return bad, good

    bad, good = asyncio.run(go())
    assert bad.status_code == 422
    assert good.status_code == 200, good.text
    assert sessions.get_store().get("v0", "p1").ctx.account_id == A


def test_lender_lookup_trace_does_not_grow():
    asyncio.run(_chat("hi", {"account_id": A}))
    assert not state.get_store().has_session("_lender_lookup")


def test_one_bad_version_dir_does_not_break_registry(tmp_path):
    from agentbase.agents_svc.versions import load_versions

    ok = tmp_path / "ok"
    ok.mkdir()
    (ok / "system_prompt.md").write_text("hi")
    (ok / "meta.yaml").write_text("fallback_reply: x\nrefusal_reply: y\n")
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / "system_prompt.md").write_text("hi")
    (bad / "tool_policy.yaml").write_text("tools: {get_acount: {}}\n")
    errors: dict[str, str] = {}
    assert list(load_versions(tmp_path, errors)) == ["ok"]
    assert list(errors) == ["bad"]


def test_mocklender_store_loads_from_arena_data_dir(monkeypatch, tmp_path):
    (tmp_path / "accounts.jsonl").write_text('{"account_id": "A-1", "lender_name": "L"}\n', encoding="utf-8")
    monkeypatch.setenv("ARENA_DATA_DIR", str(tmp_path))
    get_arena_settings.cache_clear()
    monkeypatch.setattr(state, "_store", None)
    try:
        assert list(state.get_store().accounts) == ["A-1"]
    finally:
        get_arena_settings.cache_clear()
