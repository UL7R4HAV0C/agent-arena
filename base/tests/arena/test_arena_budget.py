import asyncio

import pytest

from agentbase.arena.config import get_arena_settings
from agentbase.arena.errors import BudgetExceeded
from agentbase.arena.llm import budget as b
from agentbase.arena.llm import get_client
from agentbase.arena.llm.base import LLMMessage, LLMRequest, LLMResponse
from agentbase.arena.llm.fake import FakeLLM


def _req(scope="s1", role="agent"):
    return LLMRequest(role=role, messages=[LLMMessage(role="user", content="hi")], scope_id=scope)


def _resp():
    return LLMResponse(text="ok", input_tokens=3, output_tokens=2, provider="p", model="m")


def _guard(rows=None, **kw):
    rows = rows if rows is not None else []

    async def sink(row):
        rows.append(row)

    return b.BudgetGuard(rpm=kw.pop("rpm", 600), calls_per_hour=kw.pop("cph", 1000), sink=sink, **kw), rows


def test_scope_call_cap_raises_budget_exceeded():
    g, _ = _guard()
    g.set_limits("s1", b.ScopeLimits(max_llm_calls=2, max_tokens=10_000))

    async def go():
        await g.acquire("s1", "agent")
        await g.acquire("s1", "agent")
        with pytest.raises(BudgetExceeded):
            await g.acquire("s1", "agent")
        await g.acquire("other", "agent")  # other scopes unaffected

    asyncio.run(go())


def test_token_cap_raises():
    g, _ = _guard()
    g.set_limits("s1", b.ScopeLimits(max_llm_calls=10, max_tokens=100))

    async def go():
        await g.acquire("s1", "agent", est_tokens=50)
        await g.record("s1", "agent", _resp(), "ok", 1)
        with pytest.raises(BudgetExceeded):
            await g.acquire("s1", "agent", est_tokens=98)

    asyncio.run(go())


def test_rpm_bucket_delays_not_fails(monkeypatch):
    now = [0.0]
    slept = []

    async def fake_sleep(s):
        slept.append(s)
        now[0] += s

    monkeypatch.setattr(b, "_sleep", fake_sleep)
    g, _ = _guard(rpm=2, clock=lambda: now[0])

    async def go():
        for _ in range(3):
            await g.acquire("s", "agent")

    asyncio.run(go())
    assert len(slept) == 1 and slept[0] == pytest.approx(30.0)
    assert asyncio.run(g.usage("s"))["calls"] == 3


def test_429_retries_then_succeeds(monkeypatch):
    slept = []

    async def fake_sleep(s):
        slept.append(s)

    monkeypatch.setattr(b, "_sleep", fake_sleep)

    class Flaky:
        n = 0

        async def complete(self, req):
            Flaky.n += 1
            if Flaky.n < 3:
                e = RuntimeError("too many")
                e.status_code = 429
                raise e
            return _resp()

        async def embed(self, texts):
            return []

    g, rows = _guard()
    out = asyncio.run(b.GuardedClient(Flaky(), "agent", g).complete(_req()))
    assert out.text == "ok" and Flaky.n == 3
    assert [r["status"] for r in rows] == ["retry", "retry", "ok"]
    assert [round(s) for s in slept] == [1, 2]


def test_non_rate_error_not_retried_and_gives_up_after_four(monkeypatch):
    async def fake_sleep(s):
        pass

    monkeypatch.setattr(b, "_sleep", fake_sleep)

    class Always429:
        n = 0

        async def complete(self, req):
            Always429.n += 1
            raise RuntimeError("429 Resource exhausted")

    g, rows = _guard()
    with pytest.raises(RuntimeError):
        asyncio.run(b.GuardedClient(Always429(), "agent", g).complete(_req()))
    assert Always429.n == 4 and rows[-1]["status"] == "error"

    class Boom:
        async def complete(self, req):
            raise ValueError("bad")

    with pytest.raises(ValueError):
        asyncio.run(b.GuardedClient(Boom(), "agent", g).complete(_req()))


def test_calls_recorded_with_role_and_scope():
    g, rows = _guard()
    client = b.GuardedClient(FakeLLM("judge"), "judge", g)
    asyncio.run(client.complete(_req("camp-9", "judge")))
    assert rows[0]["scope_id"] == "camp-9" and rows[0]["role"] == "judge"
    assert rows[0]["provider"] == "fake" and rows[0]["status"] == "ok"
    u = asyncio.run(g.usage("camp-9"))
    assert u["calls"] == 1 and u["tokens"] > 0 and u["by_role"] == {"judge": 1} and u["calls_last_hour"] == 1


def test_hourly_cap():
    g, _ = _guard(cph=1)
    asyncio.run(g.acquire("s", "agent"))
    with pytest.raises(BudgetExceeded):
        asyncio.run(g.acquire("s", "agent"))


def test_registry_returns_guarded_client(monkeypatch):
    monkeypatch.setenv("ARENA_LLM_MODE", "fake")
    get_arena_settings.cache_clear()
    try:
        client = get_client("agent")
        assert type(client) is b.GuardedClient
        assert isinstance(client, FakeLLM)  # transparent to isinstance checks
    finally:
        get_arena_settings.cache_clear()


def test_concurrent_acquires_never_exceed_cap():
    g, _ = _guard(rpm=0)
    g.set_limits("s1", b.ScopeLimits(max_llm_calls=5, max_tokens=10_000))

    async def go():
        res = await asyncio.gather(*[g.acquire("s1", "agent") for _ in range(100)], return_exceptions=True)
        return res

    res = asyncio.run(go())
    assert sum(r is None for r in res) == 5
    assert all(isinstance(r, BudgetExceeded) for r in res if r is not None)
    assert asyncio.run(g.usage("s1"))["calls"] == 5


def test_concurrent_acquires_respect_hourly_cap_with_rpm_wait(monkeypatch):
    async def fast_sleep(s):
        await asyncio.sleep(0)

    monkeypatch.setattr(b, "_sleep", fast_sleep)
    g, _ = _guard(rpm=6000, cph=7)

    async def go():
        return await asyncio.gather(*[g.acquire("s", "agent") for _ in range(50)], return_exceptions=True)

    res = asyncio.run(go())
    assert sum(r is None for r in res) == 7
    assert asyncio.run(g.usage("s"))["calls_last_hour"] == 7


def test_fake_mode_not_throttled_by_global_limits(monkeypatch):
    import time

    monkeypatch.setenv("ARENA_LLM_MODE", "fake")
    get_arena_settings.cache_clear()
    monkeypatch.setattr(b, "_guard", None)
    monkeypatch.setattr(b, "_guard_mode", None)
    rows = []
    monkeypatch.setattr(b, "_db_write", lambda row: rows.append(row))
    try:
        client = get_client("agent")

        async def go():
            for _ in range(200):
                await client.complete(_req("fake-scope"))

        t0 = time.monotonic()
        asyncio.run(go())
        assert time.monotonic() - t0 < 5
        assert len(rows) == 200
    finally:
        get_arena_settings.cache_clear()
        monkeypatch.setattr(b, "_guard", None)
        monkeypatch.setattr(b, "_guard_mode", None)


def test_embed_counts_against_hourly_cap_and_is_recorded():
    g, rows = _guard(cph=1)
    client = b.GuardedClient(FakeLLM("agent"), "agent", g)
    asyncio.run(client.embed(["a"]))
    assert rows[-1]["role"] == "embed" and rows[-1]["status"] == "ok"
    with pytest.raises(BudgetExceeded):
        asyncio.run(client.embed(["b"]))
    assert asyncio.run(g.usage("embed"))["calls_last_hour"] == 1
