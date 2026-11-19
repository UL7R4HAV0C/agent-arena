import asyncio
from collections import Counter

import pytest

from agentbase.arena.cli import main as cli_main
from agentbase.arena.errors import BudgetExceeded
from agentbase.arena.llm import activity_budget as ab
from agentbase.arena.llm import budget as b


def _guard(budget, provider="sarvam", baseline=None):
    async def sink(row):
        pass

    return b.BudgetGuard(
        rpm=0,
        calls_per_hour=0,
        sink=sink,
        activity_budget=budget,
        provider_resolver=lambda role: provider,
        baseline_loader=lambda: Counter(baseline or {}),
    )


def test_activity_cap_blocks_further_calls():
    g = _guard(ab.ActivityBudget({"eval": {"sarvam_calls": 2}, "smoke": {"sarvam_calls": 5}}, {}))

    async def go():
        await g.acquire("eval:abc", "agent")
        await g.acquire("eval:def", "agent")  # cap is per activity, not per scope
        with pytest.raises(BudgetExceeded, match="activity eval"):
            await g.acquire("eval:ghi", "agent")
        await g.acquire("smoke:1", "agent")  # other activity unaffected
        await g.acquire("unprefixed-scope", "agent")  # no activity: no activity cap

    asyncio.run(go())


def test_activity_cap_is_per_provider_and_seeded_from_ledger():
    budget = ab.ActivityBudget({"eval": {"sarvam_calls": 3, "deepseek_calls": 1}}, {})
    g = _guard(budget, provider="sarvam", baseline={("eval", "sarvam"): 3, ("eval", "deepseek"): 0})
    with pytest.raises(BudgetExceeded):
        asyncio.run(g.acquire("eval:x", "agent"))  # ledger already holds 3 sarvam calls
    g2 = _guard(budget, provider="deepseek", baseline={("eval", "sarvam"): 3})
    asyncio.run(g2.acquire("eval:x", "agent"))


def test_total_cap_blocks_all_activities():
    g = _guard(ab.ActivityBudget({"eval": {"sarvam_calls": 10}, "demo": {"sarvam_calls": 10}}, {"sarvam_calls": 3}))

    async def go():
        await g.acquire("eval:1", "agent")
        await g.acquire("demo:1", "agent")
        await g.acquire("unprefixed", "agent")
        for scope in ("eval:1", "demo:1", "smoke:1", "unprefixed"):
            with pytest.raises(BudgetExceeded, match="total sarvam_calls"):
                await g.acquire(scope, "agent")

    asyncio.run(go())


def test_fake_mode_calls_not_counted_against_live_caps(monkeypatch):
    monkeypatch.setenv("ARENA_LLM_MODE", "fake")
    from agentbase.arena.config import get_arena_settings

    get_arena_settings.cache_clear()
    try:

        async def sink(row):
            pass

        zero = ab.ActivityBudget({"eval": {"sarvam_calls": 0}}, {"sarvam_calls": 0})
        g = b.BudgetGuard(rpm=0, calls_per_hour=0, sink=sink, activity_budget=zero)

        async def go():
            for _ in range(5):
                await g.acquire("eval:1", "agent")  # real default resolver: fake mode -> not a live call

        asyncio.run(go())
    finally:
        get_arena_settings.cache_clear()
    # models that are not a capped provider never add to the call counts
    row = {"scope_id": "eval:1", "model": "fake-model", "calls": 9, "tokens_in": 0, "tokens_out": 0}
    s = ab.summarize([row], ab.ActivityBudget({}, {}), {})
    assert s["total"]["calls"] == {"sarvam": 0, "deepseek": 0}


def test_concurrent_acquires_never_overshoot_cap():
    g = _guard(ab.ActivityBudget({"eval": {"sarvam_calls": 7}}, {"sarvam_calls": 100}))

    async def one():
        try:
            await g.acquire("eval:c", "agent")
            return True
        except BudgetExceeded:
            return False

    async def go():
        return await asyncio.gather(*[one() for _ in range(50)])

    assert sum(asyncio.run(go())) == 7


def test_usd_estimate_from_pricing():
    pricing = {"sarvam-m": (2.0, 6.0), "deepseek-chat": (0.0, 0.0)}
    rows = [
        {"scope_id": "eval:1", "model": "sarvam-m", "calls": 4, "tokens_in": 500_000, "tokens_out": 250_000},
        {"scope_id": "eval:2", "model": "sarvam-m", "calls": 1, "tokens_in": 1_000_000, "tokens_out": 0},
        {"scope_id": "redteam:1", "model": "deepseek-chat", "calls": 2, "tokens_in": 10, "tokens_out": 10},
    ]
    s = ab.summarize(rows, ab.ActivityBudget({"eval": {"sarvam_calls": 10}}, {"sarvam_calls": 20}), pricing)
    ev = s["activities"]["eval"]
    assert ev["usd"] == pytest.approx(1.0 + 1.5 + 2.0)  # 0.5M*2 + 0.25M*6 + 1M*2
    assert ev["calls"]["sarvam"] == 5
    assert ev["percent_of_cap"] == 50.0
    assert s["total"]["usd"] == pytest.approx(4.5)
    assert s["total"]["percent_of_cap"] == 25.0
    assert s["unpriced_models"] == ["deepseek-chat"]


def test_load_budget_and_pricing_from_yaml(tmp_path):
    (tmp_path / "budget.yaml").write_text("activities:\n  eval: {sarvam_calls: 3}\ntotal: {deepseek_calls: 9}\n")
    (tmp_path / "pricing.yaml").write_text("models:\n  m1: {usd_per_1m_input: 1.5, usd_per_1m_output: 3}\n")
    bud = ab.load_budget(tmp_path)
    assert bud.cap("eval", "sarvam") == 3 and bud.cap("eval", "deepseek") is None and bud.total_cap("deepseek") == 9
    assert ab.load_pricing(tmp_path) == {"m1": (1.5, 3.0)}
    (tmp_path / "budget.yaml").write_text("activities:\n  bogus: {sarvam_calls: 3}\n")
    with pytest.raises(ValueError, match="bogus"):
        ab.load_budget(tmp_path)


def test_shipped_config_files_parse():
    from pathlib import Path

    cfg = Path(__file__).resolve().parents[2] / "config"
    bud = ab.load_budget(cfg)
    assert set(bud.activities) == set(ab.ACTIVITIES)
    assert bud.total_cap("sarvam") and bud.total_cap("deepseek")
    assert ab.load_pricing(cfg)


def test_cli_table_lists_every_activity(monkeypatch, capsys):
    rows = [{"scope_id": "eval:1", "model": "sarvam-m", "calls": 3, "tokens_in": 200, "tokens_out": 100}]
    monkeypatch.setattr(ab, "fetch_ledger_rows", lambda: rows)
    bud = ab.ActivityBudget({"eval": {"sarvam_calls": 6}}, {"sarvam_calls": 12})
    monkeypatch.setattr(ab, "load_budget", lambda *a: bud)
    monkeypatch.setattr(ab, "load_pricing", lambda *a: {"sarvam-m": (1.0, 1.0)})
    assert cli_main(["budget"]) == 0
    out = capsys.readouterr().out
    for name in ab.ACTIVITIES + ("total",):
        assert any(line.split()[0] == name for line in out.splitlines()), name
    eval_line = next(line for line in out.splitlines() if line.startswith("eval"))
    assert "3/6" in eval_line and "50.0%" in eval_line and "0.0003" in eval_line


def test_admin_endpoint_returns_summary(monkeypatch):
    from agentbase.arena.api import routes_admin

    monkeypatch.setattr(ab, "fetch_ledger_rows", lambda: [])
    out = asyncio.run(routes_admin.admin_budget_activities())
    assert set(out["activities"]) >= set(ab.ACTIVITIES) and "total" in out


def test_scope_for_round_trips_through_activity_of():
    for act in ("eval", "redteam", "labelset", "loop", "external", "demo", "aa"):
        assert ab.activity_of(ab.scope_for(act, "0000-1111")) == act
    assert ab.activity_of(ab.scope_for("labelset", "graded:7")) == "labelset"
    assert ab.activity_of(ab.scope_for("loop", "patch:v1")) == "loop"
