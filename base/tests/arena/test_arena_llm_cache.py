import asyncio

import pytest

from agentbase.arena.config import get_arena_settings
from agentbase.arena.llm import budget as b
from agentbase.arena.llm.base import LLMMessage, LLMRequest, LLMResponse

SECRET = "sk-test-SECRET-KEY-123"


class _Inner:
    provider = "stub"
    model = "m1"

    def __init__(self):
        self.calls = 0

    async def complete(self, req):
        self.calls += 1
        return LLMResponse(text="ans", input_tokens=3, output_tokens=2, provider="stub", model="m1")

    async def embed(self, texts):
        return []


@pytest.fixture(autouse=True)
def _live(monkeypatch, tmp_path):
    monkeypatch.setenv("ARENA_LLM_MODE", "live")
    monkeypatch.setenv("ARENA_LLM_CACHE", "on")
    monkeypatch.setenv("ARENA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENAI_COMPAT_API_KEY", SECRET)
    get_arena_settings.cache_clear()
    yield
    get_arena_settings.cache_clear()


def _req(content="hi", scope="eval:1", role="judge", temperature=0.0):
    return LLMRequest(
        role=role, messages=[LLMMessage(role="user", content=content)], scope_id=scope, temperature=temperature
    )


def _client():
    rows = []

    async def sink(row):
        rows.append(row)

    guard = b.BudgetGuard(rpm=0, calls_per_hour=1000, sink=sink, provider_resolver=lambda r: None)
    inner = _Inner()
    return b.GuardedClient(inner, "judge", guard), inner, guard, rows


def _run(c, req):
    return asyncio.run(c.complete(req))


def test_second_identical_call_hits_cache():
    c, inner, _, rows = _client()
    _run(c, _req())
    r2 = _run(c, _req())
    assert inner.calls == 1 and r2.text == "ans"
    assert [r["status"] for r in rows] == ["ok", "cache"]


def test_cache_bypassed_for_replay_and_aa():
    c, inner, _, _ = _client()
    for scope in ("aa:1", "replay:x", "replay:x", "aa:1"):
        _run(c, _req(scope=scope))
    assert inner.calls == 4
    c2, inner2, _, _ = _client()
    _run(c2, _req(temperature=0.7))
    _run(c2, _req(temperature=0.7))
    _run(c2, _req(role="attacker"))
    _run(c2, _req(role="attacker"))
    assert inner2.calls == 4


def test_cache_off_and_fake_mode_never_cache(monkeypatch):
    monkeypatch.setenv("ARENA_LLM_CACHE", "off")
    get_arena_settings.cache_clear()
    c, inner, _, _ = _client()
    _run(c, _req())
    _run(c, _req())
    assert inner.calls == 2
    monkeypatch.setenv("ARENA_LLM_CACHE", "on")
    monkeypatch.setenv("ARENA_LLM_MODE", "fake")
    get_arena_settings.cache_clear()
    c, inner, _, _ = _client()
    _run(c, _req())
    _run(c, _req())
    assert inner.calls == 2


def test_cache_hit_not_counted_in_budget():
    c, _, guard, _ = _client()
    guard.set_limits("eval:1", b.ScopeLimits(max_llm_calls=1, max_tokens=10_000))
    _run(c, _req())
    _run(c, _req())  # would raise BudgetExceeded if counted
    u = asyncio.run(guard.usage("eval:1"))
    assert u["calls"] == 1 and u["tokens"] == 5 and u["calls_last_hour"] == 1


def test_different_prompt_misses():
    c, inner, _, _ = _client()
    _run(c, _req("a"))
    _run(c, _req("b"))
    assert inner.calls == 2


def test_cache_file_has_no_key_or_auth_header(tmp_path):
    c, _, _, _ = _client()
    _run(c, _req())
    files = list((tmp_path / "llm_cache").glob("*.json"))
    assert len(files) == 1
    text = files[0].read_text().lower()
    assert SECRET.lower() not in text and "authorization" not in text and "api-subscription-key" not in text
