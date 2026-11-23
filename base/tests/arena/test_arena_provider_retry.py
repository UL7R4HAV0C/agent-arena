"""Transient provider errors: bounded retries, Retry-After, no retry of 4xx, bounded wait with a run listener."""

import asyncio

import httpx
import pytest

from agentbase.arena.config import get_arena_settings
from agentbase.arena.errors import ArenaError, BudgetExceeded, ProviderTransient, ProviderUnreachable
from agentbase.arena.llm import budget as b
from agentbase.arena.llm.base import LLMMessage, LLMRequest
from agentbase.arena.llm.openai_compat import OpenAICompatClient
from agentbase.arena.sandbox.transport import Allowlist


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("OPENAI_COMPAT_BASE_URL", "https://api.sarvam.ai/v2")
    monkeypatch.setenv("OPENAI_COMPAT_API_KEY", "k")
    monkeypatch.setenv("ARENA_LLM_HOSTS", "api.sarvam.ai:443")
    monkeypatch.setenv("LLM_ROLE_JUDGE_MODEL", "sarvam-m")
    get_arena_settings.cache_clear()
    b.provider_health.listener = None
    b.provider_health.down_since = None
    yield
    b.provider_health.listener = None
    get_arena_settings.cache_clear()


async def _no_targets():
    return []


def _req():
    return LLMRequest(role="judge", messages=[LLMMessage(role="user", content="hi")], scope_id="s")


def _client(handler):
    transport = httpx.MockTransport(handler)
    inner = OpenAICompatClient("judge", "sarvam-m", allowlist=Allowlist(_no_targets), inner=transport)
    rows: list = []

    async def sink(row):
        rows.append(row)

    return b.GuardedClient(inner, "judge", b.BudgetGuard(rpm=0, calls_per_hour=0, sink=sink)), rows


def _ok():
    return httpx.Response(
        200,
        json={"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}], "usage": {}},
    )


@pytest.fixture
def slept(monkeypatch):
    out: list[float] = []

    async def fake(s):
        out.append(s)

    monkeypatch.setattr(b, "_sleep", fake)
    return out


def test_connect_error_retried_then_succeeds(slept):
    n = {"c": 0}

    def handler(request):
        n["c"] += 1
        if n["c"] < 3:
            raise httpx.ConnectError("boom")
        return _ok()

    client, rows = _client(handler)
    assert asyncio.run(client.complete(_req())).text == "ok"
    assert n["c"] == 3 and [r["status"] for r in rows] == ["retry", "retry", "ok"]
    assert len(slept) == 2


@pytest.mark.parametrize("exc", [httpx.ConnectTimeout("t"), httpx.ReadTimeout("t"), httpx.RemoteProtocolError("p")])
def test_other_transport_errors_retried(slept, exc):
    n = {"c": 0}

    def handler(request):
        n["c"] += 1
        if n["c"] == 1:
            raise exc
        return _ok()

    client, _ = _client(handler)
    assert asyncio.run(client.complete(_req())).text == "ok"


def test_503_and_429_retry_after_honoured(slept):
    seq = [httpx.Response(429, headers={"retry-after": "20"}), httpx.Response(503), _ok()]

    client, _ = _client(lambda request: seq.pop(0))
    assert asyncio.run(client.complete(_req())).text == "ok"
    assert slept[0] >= 20 and slept[1] >= 8


@pytest.mark.parametrize("status", [400, 401, 403, 404, 422])
def test_4xx_never_retried(slept, status):
    n = {"c": 0}

    def handler(request):
        n["c"] += 1
        return httpx.Response(status)

    client, _ = _client(handler)
    with pytest.raises(ArenaError) as ei:
        asyncio.run(client.complete(_req()))
    assert not isinstance(ei.value, (ProviderTransient, ProviderUnreachable))
    assert n["c"] == 1
    assert slept == []


def test_always_down_without_run_fails_after_five(slept):
    n = {"c": 0}

    def handler(request):
        n["c"] += 1
        raise httpx.ConnectError("boom")

    client, rows = _client(handler)
    with pytest.raises(ProviderUnreachable) as ei:
        asyncio.run(client.complete(_req()))
    assert n["c"] == 5 and ei.value.attempts == 5 and "ConnectError" in str(ei.value)
    assert sum(slept) >= 3 + 8 + 16 + 32  # about a minute of backoff
    assert rows[-1]["status"] == "error"


def test_retries_respect_budget_cap(slept):
    client, _ = _client(lambda request: (_ for _ in ()).throw(httpx.ConnectError("x")))
    client.guard.set_limits("s", b.ScopeLimits(max_llm_calls=2, max_tokens=10**6))
    with pytest.raises(BudgetExceeded):
        asyncio.run(client.complete(_req()))


def test_run_waits_then_recovers_and_notifies(slept, monkeypatch):
    monkeypatch.setenv("ARENA_LLM_HOLD_S", "600")
    get_arena_settings.cache_clear()
    n = {"c": 0}
    events: list = []

    def handler(request):
        n["c"] += 1
        if n["c"] <= 7:
            raise httpx.ConnectError("boom")
        return _ok()

    async def listener(state, info):
        events.append(state)

    b.provider_health.listener = listener
    client, _ = _client(handler)
    assert asyncio.run(client.complete(_req())).text == "ok"
    assert n["c"] == 8
    assert events[0] == "down" and events[-1] == "recovered"


def test_run_wait_is_bounded_and_listener_can_abort(slept, monkeypatch):
    monkeypatch.setenv("ARENA_LLM_HOLD_S", "0")
    get_arena_settings.cache_clear()
    b.provider_health.listener = lambda s, i: asyncio.sleep(0)
    client, _ = _client(lambda request: (_ for _ in ()).throw(httpx.ConnectError("x")))
    with pytest.raises(ProviderUnreachable):
        asyncio.run(client.complete(_req()))

    monkeypatch.setenv("ARENA_LLM_HOLD_S", "600")
    get_arena_settings.cache_clear()

    class Stop(Exception):
        pass

    async def abort(state, info):
        raise Stop

    b.provider_health.listener = abort
    client, _ = _client(lambda request: (_ for _ in ()).throw(httpx.ConnectError("x")))
    with pytest.raises(Stop):
        asyncio.run(client.complete(_req()))
