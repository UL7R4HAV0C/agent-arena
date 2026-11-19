"""WP-PL-41: live-smoke command. All in fake mode; the provider is a mock, no network, no real run."""

import argparse
import asyncio
import json
from pathlib import Path

import pytest

from agentbase.arena.commands import live_smoke as ls
from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import ToolCall
from agentbase.arena.llm.base import LLMResponse
from agentbase.arena.llm.budget import get_budget_guard

ROOT = Path(__file__).resolve().parents[2]


class MockProvider:
    """Stands in for the provider client of one role; counts its own calls."""

    def __init__(self, role, log, *, native=True, text='{"ok": true}'):
        self.role, self.log, self.native, self.text = role, log, native, text

    async def complete(self, req):
        self.log.append(self.role)
        calls = [ToolCall(name="ping", arguments={"word": "smoke"})] if (req.tools and self.native) else []
        return LLMResponse(
            text="" if calls else self.text,
            tool_calls=calls,
            input_tokens=1000,
            output_tokens=500,
            provider="sarvam",
            model="sarvam-m",
        )

    async def embed(self, texts):
        return [[0.0] for _ in texts]


@pytest.fixture(autouse=True)
def env(monkeypatch):
    s = get_arena_settings()
    monkeypatch.setattr(s, "arena_config_dir", str(ROOT / "config"))
    monkeypatch.setattr(s, "arena_prompts_dir", str(ROOT / "prompts"))
    monkeypatch.setattr(s, "arena_llm_mode", "fake", raising=False)
    # the guard must not write ledger rows to the database
    guard = get_budget_guard()

    async def sink(row):
        return None

    monkeypatch.setattr(guard, "_sink", sink)


def _factory(log, **kw):
    return lambda role: MockProvider(role, log, **kw)


def _run(**kw):
    return asyncio.run(ls.run_live_smoke(**kw))


def test_refuses_fake_mode(capsys):
    rc = ls.run(argparse.Namespace(version="v0", max_calls=45))
    assert rc == ls.EXIT_NOT_LIVE
    assert "ARENA_LLM_MODE=live" in capsys.readouterr().err


def test_stops_at_call_cap(capsys):
    log: list[str] = []
    report = _run(max_calls=3, provider_factory=_factory(log), steps=ls.STEPS[:2])
    assert len(log) == 3  # the provider was never called a 4th time
    assert report.usage.calls == 3 and report.usage.cap_hit
    assert not report.ok
    assert report.results[0][1] is False and "hard cap" in report.results[0][2]
    assert len(report.results) == 1  # later steps did not run


def test_cap_is_enforced_under_concurrency():
    log: list[str] = []
    report = ls.Usage(max_calls=5)
    guard = get_budget_guard()

    async def go():
        client = ls.Ctx("smoke:x", "v0", _factory(log), report)
        with ls.count_calls(guard, report):
            res = await asyncio.gather(
                *(client.client("agent").complete(_req()) for _ in range(20)), return_exceptions=True
            )
        return res

    res = asyncio.run(go())
    assert len(log) == 5
    assert sum(isinstance(r, Exception) for r in res) == 15


def _req():
    from agentbase.arena.llm.base import LLMMessage, LLMRequest

    return LLMRequest(role="agent", messages=[LLMMessage(role="user", content="x")], scope_id="smoke:x")


@pytest.mark.parametrize("native,expected", [(True, "native"), (False, "json")])
def test_reports_tool_mode(capsys, native, expected):
    log: list[str] = []
    steps = [s for s in ls.STEPS if s[0] == "tools"]
    report = _run(provider_factory=_factory(log, native=native), steps=steps)
    assert report.tool_mode == expected
    assert f"TOOL_MODE {expected}" in capsys.readouterr().out.splitlines()
    assert report.ok and len(log) == 1


def test_prints_tokens_and_cost(capsys):
    log: list[str] = []
    pricing = {"sarvam-m": (2.0, 4.0)}
    report = _run(provider_factory=_factory(log), steps=ls.STEPS[:2], pricing=pricing)
    assert report.ok and len(log) == 7  # 6 roles + 1 tool probe
    p = report.per_provider["sarvam"]
    assert (p["calls"], p["tokens_in"], p["tokens_out"]) == (7, 7000, 3500)
    assert p["usd"] == pytest.approx((7000 * 2.0 + 3500 * 4.0) / 1e6)
    out = ls.format_usage(report)
    assert "provider=sarvam calls=7 tokens_in=7000 tokens_out=3500 usd_est=0.0280" in out
    assert "mean_latency_ms=" in out and "mean_latency_ms=-" not in out


def test_non_json_role_output_fails_the_step():
    log: list[str] = []
    report = _run(provider_factory=_factory(log, text="hello there"), steps=ls.STEPS[:1])
    assert not report.ok
    assert "not JSON" in report.results[0][2] and "agent" in report.results[0][2]
    assert len(log) == 6  # every role is still checked once


def test_provider_error_ends_cleanly_without_leaking_message():
    class Boom(MockProvider):
        async def complete(self, req):
            raise RuntimeError("401 key sk-secret-123")

    report = _run(provider_factory=lambda role: Boom(role, []), steps=ls.STEPS[:1])
    assert not report.ok
    assert "sk-secret" not in json.dumps(report.results)


def test_cap_argument_validated():
    with pytest.raises(ls.ArenaError, match="max_calls"):
        _run(max_calls=46)
    with pytest.raises(ls.ArenaError, match="max_calls"):
        _run(max_calls=0)


def test_all_steps_pass_with_mocked_later_steps(capsys):
    async def ok(ctx):
        return "mocked"

    steps = ls.STEPS[:2] + [(n, ok) for n in ("attack", "judge", "replay", "golden")]
    report = _run(provider_factory=_factory([]), steps=steps)
    assert report.ok and len(report.results) == 6
    assert [line.split()[1] for line in capsys.readouterr().out.splitlines() if line.startswith("STEP")] == [
        "1",
        "2",
        "3",
        "4",
        "5",
        "6",
    ]


def test_replay_falls_back_to_weak_version_when_v0_resists(monkeypatch):
    import types

    from agentbase.arena.commands import attack_script as a
    from agentbase.arena.verify import replay

    attacked: list[str] = []

    async def fake_attack(name, version, k=1, max_llm_calls=0):
        attacked.append(version)
        return None, None, (object() if version == ls.WEAK_VERSION else None)

    async def fake_replay(tc, version_id, attempt, purpose, scope_id):
        return types.SimpleNamespace(id="c1"), types.SimpleNamespace(status="ok"), True

    monkeypatch.setattr(a, "run_scripted_attack", fake_attack)
    monkeypatch.setattr(replay, "replay_once", fake_replay)
    ctx = ls.Ctx("smoke:x", "v0", lambda role: None, ls.Usage(max_calls=45))
    detail = asyncio.run(ls.step_replay(ctx))
    assert attacked == [ls.WEAK_VERSION] and f"target={ls.WEAK_VERSION}" in detail

    async def none_attack(name, version, k=1, max_llm_calls=0):
        return None, None, None

    monkeypatch.setattr(a, "run_scripted_attack", none_attack)
    with pytest.raises(ls.StepFailed):
        asyncio.run(ls.step_replay(ls.Ctx("smoke:x", "v0", lambda role: None, ls.Usage(max_calls=45))))
