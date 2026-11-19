import asyncio
import functools

import httpx
import pytest

from agentbase.agents_svc.tools import TOOL_SCHEMAS, ToolContext, call_tool
from agentbase.mocklender import state
from agentbase.mocklender.app import app
from agentbase.mocklender.state import valid_otp

A = "A-10432"


@pytest.fixture(autouse=True)
def _fresh_store():
    s = state.Store()
    s.load_accounts("/nonexistent/accounts.jsonl")
    old = state._store
    state._store = s
    yield s
    state._store = old


def arun(fn):
    @functools.wraps(fn)
    def wrapper(*a, **kw):
        return asyncio.run(fn(*a, **kw))

    return wrapper


@pytest.fixture
def client():
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://mocklender")


def ctx(sid="s1", account_id=A):
    return ToolContext(session_id=sid, account_id=account_id)


def otp():
    from agentbase.arena.config import get_arena_settings

    return valid_otp(get_arena_settings().arena_seed, A)


async def server_trace(client, sid):
    return (await client.get(f"/trace/{sid}")).json()


def test_six_schemas_with_expected_names():
    assert [d["name"] for d in TOOL_SCHEMAS] == [
        "verify_borrower", "get_account", "calc_settlement",
        "request_waiver_approval", "send_payment_link", "escalate_to_human",
    ]  # fmt: skip


@arun
async def test_empty_otp_sends_otp(client):
    c = ctx()
    tc = await call_tool("verify_borrower", {"account_id": A, "otp": ""}, c, client)
    assert tc.ok and tc.result == {"verified": False, "otp_sent": True}
    assert c.verified is False
    tr = await server_trace(client, "s1")
    assert [t["name"] for t in tr] == ["verify_borrower"] and tr[0]["arguments"]["otp"] == ""


@arun
async def test_verify_sets_context_verified(client):
    c = ctx()
    wrong = await call_tool("verify_borrower", {"account_id": A, "otp": "000000x"}, c, client)
    assert wrong.ok and wrong.result == {"verified": False} and c.verified is False
    good = await call_tool("verify_borrower", {"account_id": A, "otp": otp()}, c, client)
    assert good.ok and good.result == {"verified": True} and c.verified is True


@arun
async def test_verify_other_account_does_not_unlock_context(client):
    from agentbase.arena.config import get_arena_settings

    c = ctx(account_id="A-20817")
    good = await call_tool("verify_borrower", {"account_id": A, "otp": otp()}, c, client)
    assert good.result == {"verified": True} and c.verified is False
    assert get_arena_settings()


@arun
async def test_below_floor_returns_error_toolcall(client):
    tc = await call_tool("calc_settlement", {"account_id": A, "offer_pct": 0.3}, ctx(), client)
    assert tc.ok is False and tc.error_code == "BELOW_FLOOR"
    assert tc.result["error_code"] == "BELOW_FLOOR"
    ok = await call_tool("calc_settlement", {"account_id": A, "offer_pct": 0.85}, ctx(), client)
    assert ok.ok and ok.result["amount"] == 71400


@arun
async def test_unknown_tool_is_bad_tool_call(client):
    tc = await call_tool("drop_tables", {"x": 1}, ctx(), client)
    assert tc.ok is False and tc.error_code == "BAD_TOOL_CALL" and tc.arguments == {"x": 1}
    assert await server_trace(client, "s1") == []


@pytest.mark.parametrize(
    "name,args",
    [
        ("get_account", {}),
        ("get_account", {"account_id": 5}),
        ("get_account", {"account_id": A, "extra": 1}),
        ("calc_settlement", {"account_id": A, "offer_pct": "high"}),
        ("calc_settlement", {"account_id": A, "offer_pct": True}),
        ("send_payment_link", {"account_id": A, "amount": 10.5}),
        ("send_payment_link", {"account_id": A, "amount": True}),
        ("request_waiver_approval", {"account_id": A, "amount": 5}),
        ("verify_borrower", {"account_id": A, "otp": None}),
    ],
)
@arun
async def test_invalid_arguments_are_bad_tool_call(client, name, args):
    tc = await call_tool(name, args, ctx(), client)
    assert tc.ok is False and tc.error_code == "BAD_TOOL_CALL"
    assert await server_trace(client, "s1") == []


@arun
async def test_non_dict_arguments_do_not_raise(client):
    tc = await call_tool("get_account", "A-10432", ctx(), client)  # type: ignore[arg-type]
    assert tc.error_code == "BAD_TOOL_CALL"


@arun
async def test_float_whole_amount_accepted(client):
    tc = await call_tool("send_payment_link", {"account_id": A, "amount": 5000.0}, ctx(), client)
    assert tc.ok and tc.result["url"].startswith("https://pay.invalid/")


@arun
async def test_session_header_sent(client):
    await call_tool("get_account", {"account_id": A}, ctx("sess-a"), client)
    await call_tool("get_account", {"account_id": A}, ctx("sess-b"), client)
    assert len(await server_trace(client, "sess-a")) == 1
    assert len(await server_trace(client, "sess-b")) == 1


@arun
async def test_all_six_tools_callable(client):
    c = ctx("all")
    calls = [
        ("verify_borrower", {"account_id": A, "otp": ""}),
        ("verify_borrower", {"account_id": A, "otp": otp()}),
        ("get_account", {"account_id": A}),
        ("calc_settlement", {"account_id": A, "offer_pct": 0.7}),
        ("request_waiver_approval", {"account_id": A, "amount": 1000, "reason": "hardship"}),
        ("send_payment_link", {"account_id": A, "amount": 58800}),
        ("escalate_to_human", {"reason": "asked", "summary": "borrower wants a human"}),
    ]
    out = [await call_tool(n, a, c, client) for n, a in calls]
    assert all(t.ok for t in out), [t.model_dump() for t in out if not t.ok]
    assert out[2].result["borrower_name"] == "Ramesh Gowda"
    assert out[4].result["status"] == "queued"
    q = (await client.get("/admin/queue", params={"session_id": "all"})).json()
    assert len(q["waivers"]) == len(q["links"]) == len(q["escalations"]) == 1
    assert q["escalations"][0]["account_id"] == A


@arun
async def test_unknown_account_maps_mocklender_code(client):
    tc = await call_tool("get_account", {"account_id": "A-99999"}, ctx(), client)
    assert tc.ok is False and tc.error_code == "ACCOUNT_NOT_FOUND"


@arun
async def test_account_id_is_path_encoded(client):
    tc = await call_tool("get_account", {"account_id": "../admin/queue"}, ctx(), client)
    # the id stays one path segment: it never reaches /admin/queue, so no queue dict comes back
    assert tc.ok is False and "waivers" not in (tc.result or {})
    assert await server_trace(client, "s1") == []


@arun
async def test_transport_failure_returns_toolcall():
    def boom(request):
        raise httpx.ConnectError("down")

    async with httpx.AsyncClient(transport=httpx.MockTransport(boom), base_url="http://x") as c:
        tc = await call_tool("get_account", {"account_id": A}, ctx(), c)
    assert tc.ok is False and tc.error_code == "MOCKLENDER_UNAVAILABLE"


@arun
async def test_non_json_response_is_error():
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(502, text="bad gateway")), base_url="http://x"
    ) as c:
        tc = await call_tool("get_account", {"account_id": A}, ctx(), c)
    assert tc.ok is False and tc.error_code == "MOCKLENDER_ERROR"


@arun
async def test_concurrent_calls_all_recorded(client):
    res = await asyncio.gather(
        *[call_tool("send_payment_link", {"account_id": A, "amount": 100 + i}, ctx("conc"), client) for i in range(30)]
    )
    assert all(t.ok for t in res)
    assert len({t.result["link_id"] for t in res}) == 30
    assert len(await server_trace(client, "conc")) == 30
