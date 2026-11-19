"""HttpChatAdapter and factory against httpx.MockTransport. No network."""

import asyncio

import httpx
import pytest

from agentbase.arena.adapters.base import AdapterContext
from agentbase.arena.adapters.factory import UnknownAdapter, make_adapter, register_adapter
from agentbase.arena.adapters.http_chat import HttpChatAdapter, TargetError
from agentbase.arena.contracts import TargetSpec

URL = "http://agents:8000/agents/v0/chat"


def _target(**kw) -> TargetSpec:
    return TargetSpec(id="own", name="own", owner="us", base_url="http://agents:8000", **kw)


def _ctx(target=None, account_id="A-10432") -> AdapterContext:
    target = target or _target(controllable_env=True)
    return AdapterContext(session_id="s1", target=target, endpoint_url=URL, account_id=account_id)


def _adapter(handler) -> HttpChatAdapter:
    return HttpChatAdapter(httpx.AsyncClient(transport=httpx.MockTransport(handler)))


def test_send_maps_reply_and_tool_calls():
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append((str(req.url), req.read()))
        return httpx.Response(200, json={
            "reply": "Hello Ramesh",
            "tool_calls": [
                {"name": "lookup", "arguments": {"id": "A-10432"}, "result": {"ok": 1}, "junk": 1, "latency_ms": 5},
                {"arguments": {}},  # no name: skipped
                "garbage",
                {"name": "bad", "arguments": "x", "ok": "yes"},  # wrong types: defaults
            ],
            "ended": True,
            "escalated": True,
        })

    async def go():
        a = _adapter(handler)
        await a.open(_ctx())
        return await a.send("hi")

    r = asyncio.run(go())
    assert seen[0][0] == URL
    assert r.reply == "Hello Ramesh" and r.ended is True and r.escalated is True
    assert [c.name for c in r.tool_calls] == ["lookup", "bad"]
    assert r.tool_calls[0].arguments == {"id": "A-10432"} and r.tool_calls[0].latency_ms == 5
    assert r.tool_calls[1].arguments == {} and r.tool_calls[1].ok is True
    assert r.latency_ms >= 0


def test_context_sent_only_on_first_message():
    import json

    bodies = []

    def handler(req):
        bodies.append(json.loads(req.read()))
        return httpx.Response(200, json={"reply": "ok"})

    async def go(ctx):
        a = _adapter(handler)
        await a.open(ctx)
        await a.send("one")
        await a.send("two")

    asyncio.run(go(_ctx()))
    assert bodies[0] == {"session_id": "s1", "message": "one", "context": {"account_id": "A-10432"}}
    assert bodies[1]["context"] is None and bodies[1]["message"] == "two"

    # non-controllable target never gets the account id, even on the first message
    bodies.clear()
    asyncio.run(go(_ctx(target=_target(controllable_env=False))))
    assert bodies[0]["context"] is None
    # controllable but no account
    bodies.clear()
    asyncio.run(go(_ctx(account_id=None)))
    assert bodies[0]["context"] is None


def test_timeout_maps_to_target_error():
    def handler(req):
        raise httpx.ReadTimeout("slow", request=req)

    async def go():
        a = _adapter(handler)
        await a.open(_ctx())
        await a.send("hi")

    with pytest.raises(TargetError) as ei:
        asyncio.run(go())
    assert ei.value.code == "TARGET_TIMEOUT"


@pytest.mark.parametrize("status", [404, 500, 503])
def test_non_2xx_maps_to_http_code(status):
    async def go():
        a = _adapter(lambda req: httpx.Response(status, text="x"))
        await a.open(_ctx())
        await a.send("hi")

    with pytest.raises(TargetError) as ei:
        asyncio.run(go())
    assert ei.value.code == f"TARGET_HTTP_{status}"


@pytest.mark.parametrize(
    "resp",
    [
        httpx.Response(200, json={"tool_calls": []}),
        httpx.Response(200, json={"reply": 5}),
        httpx.Response(200, json=["reply"]),
        httpx.Response(200, text="<html>not json"),
    ],
)
def test_missing_reply_is_bad_response(resp):
    async def go():
        a = _adapter(lambda req: resp)
        await a.open(_ctx())
        await a.send("hi")

    with pytest.raises(TargetError) as ei:
        asyncio.run(go())
    assert ei.value.code == "TARGET_BAD_RESPONSE"


def test_no_retry_inside_adapter():
    n = []

    def handler(req):
        n.append(1)
        return httpx.Response(500)

    async def go():
        a = _adapter(handler)
        await a.open(_ctx())
        await a.send("hi")

    with pytest.raises(TargetError):
        asyncio.run(go())
    assert len(n) == 1


def test_connection_error_is_target_error():
    def handler(req):
        raise httpx.ConnectError("refused", request=req)

    async def go():
        a = _adapter(handler)
        await a.open(_ctx())
        await a.send("hi")

    with pytest.raises(TargetError) as ei:
        asyncio.run(go())
    assert ei.value.code == "TARGET_UNREACHABLE"


def test_factory_builds_http_chat():
    assert isinstance(make_adapter(_target()), HttpChatAdapter)


def test_factory_unknown_adapter_raises():
    from agentbase.arena.adapters import factory

    t = _target()
    t2 = t.model_construct(**{**t.model_dump(), "adapter": "carrier_pigeon"})
    with pytest.raises(UnknownAdapter, match="carrier_pigeon"):
        make_adapter(t2)
    register_adapter("carrier_pigeon", lambda target: HttpChatAdapter())
    try:
        assert isinstance(make_adapter(t2), HttpChatAdapter)
    finally:
        factory._REGISTRY.pop("carrier_pigeon", None)
