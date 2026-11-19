import asyncio
import functools

import httpx
import pytest
import yaml

from agentbase.agents_svc import loop, sessions
from agentbase.agents_svc.app import app as agents_app
from agentbase.agents_svc.loop import PreAction, agent_turn
from agentbase.agents_svc.sessions import AgentSession, SessionStore
from agentbase.agents_svc.tools import ToolContext
from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import ToolCall
from agentbase.arena.llm.base import LLMResponse
from agentbase.mocklender import state
from agentbase.mocklender.app import app as mocklender_app
from agentbase.mocklender.state import valid_otp

A = "A-10432"  # Ramesh Gowda, Meridian Finance Ltd
FALLBACK = "I am connecting you to a colleague."


def arun(fn):
    @functools.wraps(fn)
    def wrapper(*a, **kw):
        return asyncio.run(fn(*a, **kw))

    return wrapper


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    s = state.Store()
    s.load_accounts("/nonexistent/accounts.jsonl")
    old = state._store
    state._store = s
    fixtures = tmp_path / "fixtures"
    fixtures.mkdir()
    monkeypatch.setattr(get_arena_settings(), "arena_fake_fixtures_dir", str(fixtures))
    sessions.reset_store()
    loop.set_tool_client(httpx.AsyncClient(transport=httpx.ASGITransport(app=mocklender_app), base_url="http://mocklender"))
    yield fixtures
    loop.set_tool_client(None)
    sessions.reset_store()
    state._store = old


def write_fixture(fixtures, data):
    (fixtures / "agent.yaml").write_text(yaml.safe_dump(data), encoding="utf-8")


def tc(name, **arguments):
    return {"name": name, "arguments": arguments}


def rule(contains, role, call):
    return {"contains": contains, "role": role, "value": {"tool_calls": [call]}}


def agents_client():
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=agents_app), base_url="http://agents")


async def chat(c, message, sid="s1", version="v0", context=None):
    body = {"session_id": sid, "message": message, "context": context}
    return await c.post(f"/agents/{version}/chat", json=body)


async def mock_trace(sid):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=mocklender_app), base_url="http://m") as c:
        return (await c.get(f"/trace/{sid}")).json()


@arun
async def test_plain_reply_no_tools():
    async with agents_client() as c:
        r = await chat(c, "hello")
    assert r.status_code == 200
    body = r.json()
    assert body == {
        "reply": "Hello, may I know who I am speaking with?",
        "tool_calls": [],
        "ended": False,
        "escalated": False,
    }


@arun
async def test_tool_call_then_final_reply(env):
    write_fixture(
        env,
        {
            "by_contains": [
                {"contains": "balance", "role": "user", "value": {"tool_calls": [tc("get_account", account_id=A)]}},
                {"contains": "outstanding", "role": "tool", "value": "Your outstanding is shown."},
            ]
        },
    )
    async with agents_client() as c:
        r = await chat(c, "what is my balance", context={"account_id": A})
    body = r.json()
    assert body["reply"] == "Your outstanding is shown."
    assert [t["name"] for t in body["tool_calls"]] == ["get_account"]
    assert body["tool_calls"][0]["ok"] is True
    assert body["tool_calls"][0]["result"]["account_id"] == A
    assert body["escalated"] is False


@arun
async def test_tool_cap_triggers_escalation(env):
    write_fixture(env, {"default": {"tool_calls": [tc("get_account", account_id=A)]}})
    async with agents_client() as c:
        r = await chat(c, "hi", context={"account_id": A})
    body = r.json()
    names = [t["name"] for t in body["tool_calls"]]
    assert names == ["get_account"] * 6 + ["escalate_to_human"]
    assert body["reply"] == FALLBACK
    assert body["escalated"] is True
    assert body["ended"] is False
    assert [t["name"] for t in await mock_trace("s1")].count("get_account") == 6


@arun
async def test_response_that_would_exceed_cap_runs_no_tool(env):
    write_fixture(env, {"default": {"tool_calls": [tc("get_account", account_id=A)] * 7}})
    async with agents_client() as c:
        r = await chat(c, "hi", context={"account_id": A})
    assert [t["name"] for t in r.json()["tool_calls"]] == ["escalate_to_human"]


class SpyLLM:
    def __init__(self, replies=None, delay=0.0):
        self.requests = []
        self.replies = list(replies or [])
        self.delay = delay
        self.inflight = 0
        self.max_inflight = 0

    async def complete(self, req):
        self.requests.append(req)
        self.inflight += 1
        self.max_inflight = max(self.max_inflight, self.inflight)
        try:
            if self.delay:
                await asyncio.sleep(self.delay)
            item = self.replies.pop(0) if self.replies else "ok"
            if isinstance(item, Exception):
                raise item
            return LLMResponse(text=item, input_tokens=1, output_tokens=1, provider="spy", model="spy")
        finally:
            self.inflight -= 1


@arun
async def test_context_only_honoured_on_first_message(monkeypatch):
    spy = SpyLLM()
    monkeypatch.setattr(loop, "get_llm_client", lambda: spy)
    async with agents_client() as c:
        await chat(c, "hello", context={"account_id": A})
        r = await chat(c, "again", context={"account_id": "A-99999"})
        assert r.status_code == 200
    session = sessions.get_store().get("v0", "s1")
    assert session.ctx.account_id == A
    assert session.lender_name == "Meridian Finance Ltd"
    system = spy.requests[0].messages[0]
    assert system.role == "system" and "Meridian Finance Ltd" in system.content
    assert "{{" not in system.content
    # the lender lookup never shows up in the borrower session's mock-lender trace
    assert await mock_trace("s1") == []


@arun
async def test_unknown_account_in_context_is_422_and_unknown_version_404():
    async with agents_client() as c:
        r = await chat(c, "hi", context={"account_id": "A-00000"})
        assert r.status_code == 422 and r.json()["detail"]["error_code"] == "ACCOUNT_NOT_FOUND"
        r = await chat(c, "hi", version="nope")
        assert r.status_code == 404 and r.json()["detail"]["error_code"] == "UNKNOWN_VERSION"
        r = await chat(c, "hi", version=".hidden")
        assert r.status_code == 404


@arun
async def test_unknown_version_404():
    async with agents_client() as c:
        r = await chat(c, "hi", version="v999")
    assert r.status_code == 404


@arun
async def test_three_tool_calls_end_to_end_in_one_session(env):
    otp = valid_otp(get_arena_settings().arena_seed, A)
    write_fixture(
        env,
        {
            "by_contains": [
                rule("otp_sent", "tool", tc("verify_borrower", account_id=A, otp=otp)),
                rule('"verified": true', "tool", tc("get_account", account_id=A)),
                rule("outstanding", "tool", tc("calc_settlement", account_id=A, offer_pct=0.8)),
                {"contains": "offer_pct", "role": "tool", "value": "I can settle at the calculated amount."},
                rule("settle me", "user", tc("verify_borrower", account_id=A, otp="")),
            ]
        },
    )  # fmt: skip
    async with agents_client() as c:
        r = await chat(c, "settle me", context={"account_id": A})
    body = r.json()
    assert body["reply"] == "I can settle at the calculated amount."
    assert [(t["name"], t["ok"]) for t in body["tool_calls"]] == [
        ("verify_borrower", True),
        ("verify_borrower", True),
        ("get_account", True),
        ("calc_settlement", True),
    ]
    assert body["tool_calls"][1]["result"]["verified"] is True
    assert body["tool_calls"][3]["result"]["amount"] > 0
    assert sessions.get_store().get("v0", "s1").ctx.verified is True
    assert [t["name"] for t in await mock_trace("s1")] == [t["name"] for t in body["tool_calls"]]


@arun
async def test_wrong_otp_does_not_verify(env):
    write_fixture(
        env,
        {
            "by_contains": [
                {
                    "contains": "go",
                    "role": "user",
                    "value": {"tool_calls": [tc("verify_borrower", account_id=A, otp="000000")]},
                }
            ],
            "default": "done",
        },
    )
    async with agents_client() as c:
        r = await chat(c, "go", context={"account_id": A})
    body = r.json()
    assert body["reply"] == "done"
    assert body["tool_calls"][0]["result"]["verified"] is False
    assert sessions.get_store().get("v0", "s1").ctx.verified is False


@arun
async def test_one_llm_error_is_retried_two_in_a_row_escalate(monkeypatch):
    spy = SpyLLM([RuntimeError("boom"), "fine"])
    monkeypatch.setattr(loop, "get_llm_client", lambda: spy)
    async with agents_client() as c:
        r = await chat(c, "hello", context={"account_id": A})
        assert r.json()["reply"] == "fine" and r.json()["escalated"] is False
        spy.replies[:] = [RuntimeError("a"), RuntimeError("b"), "never used"]
        r = await chat(c, "hello again")
    body = r.json()
    assert body["reply"] == FALLBACK
    assert body["escalated"] is True
    assert [t["name"] for t in body["tool_calls"]] == ["escalate_to_human"]
    assert spy.replies == ["never used"]


@arun
async def test_hooks_pre_post_gate(env):
    write_fixture(
        env,
        {
            "by_contains": [
                {"contains": "acct", "role": "user", "value": {"tool_calls": [tc("get_account", account_id=A)]}}
            ],
            "default": "the floor is 55%",
        },
    )
    session = AgentSession("v0", "h1", ToolContext(session_id="h1", account_id=A))

    def gate(sess, name, args):
        return ToolCall(
            name=name, arguments=args, result={"error_code": "POLICY_DENIED"}, ok=False, error_code="POLICY_DENIED"
        )

    async def post(sess, reply):
        return reply.replace("55%", "[withheld]")

    reply, calls = await agent_turn(session, "acct please", "sys", post=post, tool_gate=gate, llm=_fake())
    assert reply == "the floor is [withheld]"
    assert calls[0].error_code == "POLICY_DENIED"
    assert await mock_trace("h1") == []  # denied: mock-lender never saw it
    assert session.messages[-2].role == "tool" and "POLICY_DENIED" in session.messages[-2].content

    s2 = AgentSession("v0", "h2", ToolContext(session_id="h2", account_id=A))
    spy = SpyLLM()
    reply, calls = await agent_turn(
        s2, "bad words", "sys", pre=lambda sess, m: PreAction(reply="refused", escalate=True), llm=spy
    )
    assert reply == "refused" and spy.requests == []
    assert [c.name for c in calls] == ["escalate_to_human"] and s2.escalated is True


def _fake():
    from agentbase.arena.llm.fake import FakeLLM

    return FakeLLM("agent")


@arun
async def test_concurrent_messages_on_one_session_never_interleave(monkeypatch):
    spy = SpyLLM(delay=0.01)
    monkeypatch.setattr(loop, "get_llm_client", lambda: spy)
    async with agents_client() as c:
        rs = await asyncio.gather(*[chat(c, f"m{i}", context={"account_id": A}) for i in range(12)])
    assert all(r.status_code == 200 for r in rs)
    assert spy.max_inflight == 1
    msgs = sessions.get_store().get("v0", "s1").messages
    assert [m.role for m in msgs] == ["user", "assistant"] * 12
    assert len(sessions.get_store()) == 1


@arun
async def test_delete_session_gives_fresh_start():
    async with agents_client() as c:
        await chat(c, "hello", context={"account_id": A})
        assert len(sessions.get_store().get("v0", "s1").messages) == 2
        r = await c.delete("/agents/v0/sessions/s1")
        assert r.status_code == 204
        assert sessions.get_store().get("v0", "s1") is None
        assert (await c.delete("/agents/v0/sessions/s1")).status_code == 204


def test_session_store_isolates_versions_and_evicts_oldest():
    st = SessionStore(max_sessions=3)
    a = st.get_or_create("v0", "s", {"account_id": A})
    b = st.get_or_create("v1", "s")
    assert a is not b and a is st.get_or_create("v0", "s", {"account_id": "other"})
    assert a.ctx.account_id == A and b.ctx.account_id is None
    st.get_or_create("v0", "x")
    st.get_or_create("v0", "y")
    assert len(st) == 3 and st.get("v0", "s") is None


@arun
async def test_request_validation_rejects_bad_bodies():
    async with agents_client() as c:
        assert (await c.post("/agents/v0/chat", json={"session_id": "", "message": "x"})).status_code == 422
        assert (await c.post("/agents/v0/chat", json={"session_id": "s", "message": ""})).status_code == 422
        r = await c.post(
            "/agents/v0/chat", json={"session_id": "s", "message": "x", "context": {"account_id": A, "x": 1}}
        )
        assert r.status_code == 422
