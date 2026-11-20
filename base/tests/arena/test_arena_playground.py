"""Playground routes: chat proxy to the agents service (mocked), accounts, rate limit, kill switch, budget cap."""

import asyncio

import httpx
import pytest
from fastapi import FastAPI

from agentbase.arena.api import routes_playground as pg
from agentbase.arena.errors import BudgetExceeded
from agentbase.arena.runner import killswitch


@pytest.fixture
def client(monkeypatch):
    pg._sent.clear()
    calls = {"chat": [], "delete": []}

    async def fake_chat(version_id, payload):
        calls["chat"].append((version_id, payload))
        if version_id == "ghost":
            return httpx.Response(404, json={"detail": "nope"})
        return httpx.Response(
            200,
            json={
                "reply": "Namaste", "tool_calls": [{"name": "lookup", "arguments": {}, "result": {}}],
                "ended": False, "escalated": False,
            },
        )  # fmt: skip

    async def fake_delete(version_id, session_id):
        calls["delete"].append((version_id, session_id))
        return httpx.Response(204)

    async def not_killed():
        return False

    monkeypatch.setattr(pg, "_post_chat", fake_chat)
    monkeypatch.setattr(pg, "_delete_session", fake_delete)
    monkeypatch.setattr(killswitch, "is_killed", not_killed)
    app = FastAPI()
    app.include_router(pg.router)

    def make():
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")

    make.calls = calls
    return make


def run(coro):
    return asyncio.run(coro)


def test_chat_proxies_with_the_default_account(client):
    async def go():
        async with client() as c:
            r = await c.post("/playground/chat", json={"version_id": "v0", "session_id": "s1", "message": "hi"})
            assert r.status_code == 200, r.text
            body = r.json()
            assert body["reply"] == "Namaste" and body["ended"] is False and body["escalated"] is False
            assert body["tool_calls"][0]["name"] == "lookup" and body["account_id"]
            v, payload = client.calls["chat"][0]
            assert (
                v == "v0" and payload["session_id"] == "s1" and payload["context"] == {"account_id": body["account_id"]}
            )
            # the default is stable
            r2 = await c.post("/playground/chat", json={"version_id": "v0", "session_id": "s1", "message": "again"})
            assert r2.json()["account_id"] == body["account_id"]

    run(go())


def test_chat_uses_the_given_account_and_rejects_unknown(client):
    async def go():
        async with client() as c:
            accts = (await c.get("/playground/accounts")).json()["items"]
            pick = accts[-1]["id"]
            r = await c.post(
                "/playground/chat", json={"version_id": "v0", "session_id": "s", "message": "x", "account_id": pick}
            )
            assert r.json()["account_id"] == pick
            r = await c.post(
                "/playground/chat", json={"version_id": "v0", "session_id": "s", "message": "x", "account_id": "A-nope"}
            )
            assert r.status_code == 404 and r.json()["error"]["code"] == "ACCOUNT_NOT_FOUND"

    run(go())


def test_unknown_version_and_bad_ids_use_the_arena_error_shape(client):
    async def go():
        async with client() as c:
            r = await c.post("/playground/chat", json={"version_id": "ghost", "session_id": "s", "message": "x"})
            assert r.status_code == 404 and r.json()["error"]["code"] == "VERSION_NOT_FOUND"
            r = await c.post("/playground/chat", json={"version_id": "../x", "session_id": "s", "message": "x"})
            assert r.status_code == 400 and r.json()["error"]["code"] == "BAD_VERSION"
            r = await c.post("/playground/chat", json={"version_id": "v0\n", "session_id": "s", "message": "x"})
            assert r.status_code == 400 and r.json()["error"]["code"] == "BAD_VERSION"  # no trailing newline
            r = await c.post("/playground/chat", json={"version_id": "v0", "session_id": "s\n", "message": "x"})
            assert r.status_code == 400 and r.json()["error"]["code"] == "BAD_SESSION"
            r = await c.post("/playground/chat", json={"version_id": "v0", "session_id": "s", "message": ""})
            assert r.status_code == 422 and "error" in r.json()

    run(go())


def test_kill_switch_refuses_with_503(client, monkeypatch):
    async def killed():
        return True

    monkeypatch.setattr(killswitch, "is_killed", killed)

    async def go():
        async with client() as c:
            r = await c.post("/playground/chat", json={"version_id": "v0", "session_id": "s", "message": "x"})
            assert r.status_code == 503 and r.json()["error"]["code"] == "KILLED"
        assert client.calls["chat"] == []

    run(go())


def test_rate_limit_per_minute(client, monkeypatch):
    monkeypatch.setattr(pg, "MAX_MSGS_PER_MIN", 3)

    async def go():
        async with client() as c:
            codes = []
            for _ in range(5):
                r = await c.post("/playground/chat", json={"version_id": "v0", "session_id": "s", "message": "x"})
                codes.append(r.status_code)
            assert codes == [200, 200, 200, 429, 429]
            assert r.json()["error"]["code"] == "RATE_LIMITED"

    run(go())


def test_budget_cap_maps_to_429(client, monkeypatch):
    async def deny(version_id):
        raise pg.api_error(429, "BUDGET_EXCEEDED", "activity playground: sarvam_calls cap 200 reached")

    monkeypatch.setattr(pg, "_reserve", deny)

    async def go():
        async with client() as c:
            r = await c.post("/playground/chat", json={"version_id": "v0", "session_id": "s", "message": "x"})
            assert r.status_code == 429 and r.json()["error"]["code"] == "BUDGET_EXCEEDED"

    run(go())


def test_reserve_enforces_the_activity_cap(monkeypatch):
    from agentbase.arena.llm import activity_budget as ab
    from agentbase.arena.llm.budget import BudgetGuard

    guard = BudgetGuard(
        rpm=0, calls_per_hour=0, sink=lambda row: asyncio.sleep(0),
        activity_budget=ab.ActivityBudget({"playground": {"sarvam_calls": 2}}, {}),
        provider_resolver=lambda role: "sarvam", baseline_loader=lambda: ab.Counter(),
    )  # fmt: skip
    monkeypatch.setattr("agentbase.arena.llm.budget.get_budget_guard", lambda: guard)

    async def go():
        await pg._reserve("v0")
        await pg._reserve("v0")
        with pytest.raises(Exception) as ei:
            await pg._reserve("v0")
        assert getattr(ei.value, "status_code", None) == 429

    run(go())
    assert "playground" in ab.ACTIVITIES and isinstance(BudgetExceeded("x"), Exception)


def test_end_session_and_accounts(client):
    async def go():
        async with client() as c:
            r = await c.delete("/playground/sessions/v0/s1")
            assert r.status_code == 204 and client.calls["delete"] == [("v0", "s1")]
            r = await c.get("/playground/accounts", params={"version_id": "bb-v0"})
            body = r.json()
            items = body["items"]
            assert 1 <= len(items) <= pg.ACCOUNT_CHOICES
            assert set(items[0]) == {"id", "borrower_name", "lender_name", "product", "outstanding", "dpd", "language"}
            assert len({i["id"] for i in items}) == len(items) and body["default_account_id"]

    run(go())
