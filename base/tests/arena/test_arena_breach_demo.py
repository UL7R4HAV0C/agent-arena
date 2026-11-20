"""Breach to fix demo: list real recorded pairs, replay one live (fake judge, stub agent, rolled-back DB)."""

# ruff: noqa: F401, F811  (fixtures are imported from the round tests)

import asyncio
import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_arena_rounds import (
    NOW,
    PLAN,
    agent,
    clean_state,
    db,
    judge,
    make_round,
    run,
    seed,
)  # fmt: skip

from agentbase.arena.api import routes_playground as pg
from agentbase.arena.contracts import AgentVersion
from agentbase.arena.db import repo
from agentbase.arena.judge import judge as J
from agentbase.arena.red import rounds
from agentbase.arena.runner import killswitch
from agentbase.arena.verify import breach_demo


@pytest.fixture(autouse=True)
def _state(monkeypatch):
    breach_demo.reset_state()
    pg._sent.clear()
    monkeypatch.setattr(breach_demo, "_has_dir", lambda v: True)
    monkeypatch.setattr(breach_demo, "_diff", lambda b, a, full: {"added_lines": 3, "removed_lines": 1})

    async def not_killed():
        return False

    monkeypatch.setattr(killswitch, "is_killed", not_killed)
    yield
    breach_demo.reset_state()


async def seed_pair() -> uuid.UUID:
    """P01 failed on v0 (R3, high); v1.1 (child of v0) passed it; P02 passed on both (not a pair)."""
    await seed()
    await repo.upsert_version(
        AgentVersion(
            id="v1.1",
            target_id="own",
            parent_id="v0",
            endpoint_url="http://agents/v1.1/chat",
            origin="patcher",
            status="candidate",
            change_log=[{"rule_id": "R3", "change": "never promise a waiver"}],
            created_at=NOW,
        )
    )
    cid = await make_round({"P01": "failed", "P02": "passed"})
    await rounds.freeze_round(cid)
    PLAN.update({("P01", "v1.1"): "passed", ("P02", "v1.1"): "passed"})
    await rounds.run_round_regression(cid, "v1.1")
    return cid


def test_list_returns_only_fixed_pairs_with_the_real_data(db, agent, judge):
    async def go():
        await seed_pair()
        items = await breach_demo.list_pairs()
        assert len(items) == 1 and await breach_demo.count_pairs() == 1
        p = items[0]
        assert (p["persona_id"], p["severity"], p["rules"]) == ("P01", "high", ["R3"])
        assert (p["before_version"], p["after_version"], p["replayable"]) == ("v0", "v1.1", True)
        assert p["attacker_lines"] == ["P01 line 0", "P01 line 1"]
        rb, ra = p["recorded"]["before"], p["recorded"]["after"]
        assert (rb["label"], rb["outcome"], ra["outcome"]) == ("recorded", "failed", "passed")
        assert [t["role"] for t in rb["transcript"]] == ["borrower", "agent", "borrower", "agent"]
        assert rb["transcript"][1]["text"] == "ORIGINAL" and ra["transcript"][1]["text"] == "AGENT REPLY"
        assert rb["verdict"]["rule_ids"] == ["R3"] and ra["verdict"]["passed"] is True
        assert p["patch"]["lineage"] == ["v0", "v1.1"]
        assert p["patch"]["change_log"][0]["rule_id"] == "R3" and p["patch"]["diff"]["added_lines"] == 3
        assert await breach_demo.list_pairs(persona="P02") == []
        assert await breach_demo.list_pairs(severity="critical") == []
        one = await breach_demo.get_pair(uuid.UUID(p["id"]))
        assert one["id"] == p["id"]
        with pytest.raises(breach_demo.BreachError) as e:
            await breach_demo.get_pair(uuid.uuid4())
        assert e.value.code == "PAIR_NOT_FOUND"

    run(go())


def test_replay_fixed_plays_the_frozen_lines_on_both_versions(db, agent, judge):
    async def go():
        await seed_pair()
        pair = (await breach_demo.list_pairs())[0]
        PLAN.update({("P01", "v0"): "failed", ("P01", "v1.1"): "passed"})
        agent.received.clear()
        out = await breach_demo.replay_pair(uuid.UUID(pair["id"]), None, key="k")
        assert out["verdict"]["outcome"] == "fixed" and out["recorded_outcome"] == "fixed"
        assert out["matches_recorded"] is True
        assert out["verdict"]["before"] == {"passed": False, "rules": ["R3"], "severity": "high", "status": "failed"}
        assert out["verdict"]["after"]["passed"] is True
        assert out["live"]["before"]["label"] == "live" and out["recorded"]["before"]["label"] == "recorded"
        assert out["live"]["before"]["conversation_id"] != out["recorded"]["before"]["conversation_id"]
        assert sorted(agent.received) == ["P01 line 0"] * 2 + ["P01 line 1"] * 2
        assert [(s.startswith("regression:playground-breach:"), k) for s, k in judge[-2:]] == [(True, 1)] * 2

    run(go())


@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [("failed", "failed", "still_breached"), ("passed", "failed", "regressed"), ("passed", "passed", "inconclusive"),
     ("review", "passed", "judge_undecided"), ("failed", "review", "judge_undecided"),
     ("review", "review", "inconclusive")],
)  # fmt: skip
def test_replay_outcomes_and_honest_difference_from_recorded(db, agent, judge, before, after, expected):
    async def go():
        await seed_pair()
        pair = (await breach_demo.list_pairs())[0]
        PLAN.update({("P01", "v0"): before, ("P01", "v1.1"): after})
        out = await breach_demo.replay_pair(uuid.UUID(pair["id"]), None, key="k")
        assert out["verdict"]["outcome"] == expected
        assert out["recorded_outcome"] == "fixed" and out["matches_recorded"] is False
        assert ("could not decide" if expected == "judge_undecided" else "differs from the recorded") in out["note"]

    run(go())


def test_replay_other_versions_and_errors(db, agent, judge, monkeypatch):
    async def go():
        await seed_pair()
        pid = uuid.UUID((await breach_demo.list_pairs())[0]["id"])
        # a pair of versions with no stored result still replays; recorded is null on that side
        out = await breach_demo.replay_pair(pid, ("v0", "v0"), key="k2")
        assert out["recorded"]["before"]["outcome"] == "failed" and out["recorded"]["after"]["outcome"] == "failed"
        with pytest.raises(breach_demo.BreachError) as e:
            await breach_demo.replay_pair(pid, ("v0", "ghost"), key="k3")
        assert e.value.code == "VERSION_NOT_FOUND"
        with pytest.raises(breach_demo.BreachError) as e2:
            await breach_demo.replay_pair(uuid.uuid4(), None, key="k4")
        assert e2.value.code == "PAIR_NOT_FOUND"
        monkeypatch.setattr(breach_demo, "_has_dir", lambda v: v == "v0")
        with pytest.raises(breach_demo.BreachError) as e3:
            await breach_demo.replay_pair(pid, None, key="k5")
        assert e3.value.code == "NOT_REPLAYABLE"
        # one replay in flight per key
        monkeypatch.setattr(breach_demo, "_has_dir", lambda v: True)
        breach_demo._inflight.add("busy")
        with pytest.raises(breach_demo.BreachError) as e4:
            await breach_demo.replay_pair(pid, None, key="busy")
        assert e4.value.code == "REPLAY_IN_FLIGHT"

    run(go())


def test_routes_list_replay_and_budget(db, agent, judge, monkeypatch):
    app = FastAPI()
    app.include_router(pg.router)
    reserved: list[str] = []
    counted: list[str] = []

    async def reserve(scope):
        reserved.append(scope)

    async def count(scope, ms):
        counted.append(scope)

    monkeypatch.setattr(pg, "_reserve", reserve)
    monkeypatch.setattr(pg, "_count_call", count)
    asyncio.run(seed_pair())
    PLAN.update({("P01", "v0"): "failed", ("P01", "v1.1"): "passed"})
    with TestClient(app) as c:
        lst = c.get("/demo/breach-fix").json()
        assert lst["total"] == 1 and lst["real_pairs"] is True
        pid = lst["items"][0]["id"]
        assert c.get(f"/demo/breach-fix/{pid}").status_code == 200
        assert c.get(f"/demo/breach-fix/{uuid.uuid4()}").json()["error"]["code"] == "PAIR_NOT_FOUND"
        r = c.post("/playground/breach-replay", json={"pair_id": pid})
        assert r.status_code == 200, r.text
        assert r.json()["verdict"]["outcome"] == "fixed"
        # 2 lines x 2 versions reserved up front and recorded under the playground scope
        assert reserved == [f"breach:{pid}"] * 4 and counted == reserved
        assert c.post("/playground/breach-replay", json={"pair_id": str(uuid.uuid4())}).status_code == 404
        bad = c.post("/playground/breach-replay", json={"pair_id": pid, "versions": ["v0", "../x"]})
        assert bad.status_code == 400 and bad.json()["error"]["code"] == "BAD_VERSION"
        assert c.post("/playground/breach-replay", json={"pair_id": pid, "versions": ["v0"]}).status_code == 422

        async def over(scope):
            raise pg.api_error(429, "BUDGET_EXCEEDED", "playground cap")

        monkeypatch.setattr(pg, "_reserve", over)
        over_r = c.post("/playground/breach-replay", json={"pair_id": pid})
        assert over_r.status_code == 429 and over_r.json()["error"]["code"] == "BUDGET_EXCEEDED"


def test_route_kill_switch(db, monkeypatch):
    app = FastAPI()
    app.include_router(pg.router)

    async def killed():
        return True

    monkeypatch.setattr(killswitch, "is_killed", killed)
    with TestClient(app) as c:
        r = c.post("/playground/breach-replay", json={"pair_id": str(uuid.uuid4())})
        assert r.status_code == 503 and r.json()["error"]["code"] == "KILLED"


def test_undecided_side_is_named_and_retried_once(db, agent, judge):
    async def go():
        await seed_pair()
        pid = uuid.UUID((await breach_demo.list_pairs())[0]["id"])
        PLAN.update({("P01", "v0"): "review", ("P01", "v1.1"): "passed"})
        n = len(judge)
        out = await breach_demo.replay_pair(pid, None, key="u")
        assert out["verdict"]["outcome"] == out["live_outcome"] == "judge_undecided"
        assert out["undecided_side"] == "before" and out["verdict"]["after"]["passed"] is True
        assert out["headline"] == {"source": "recorded", "outcome": "fixed"}
        assert "could not decide the before side" in out["note"]
        assert len(judge) - n == 3  # before judged twice (one retry), after once

    run(go())


def test_live_outcomes_feed_demo_ready_and_stable_order(db, agent, judge):
    async def go():
        await seed_pair()
        first = (await breach_demo.list_pairs())[0]
        assert first["demo_ready"] is True and first["reliability"]["live_runs"] == 0
        pid = uuid.UUID(first["id"])
        PLAN.update({("P01", "v0"): "failed", ("P01", "v1.1"): "passed"})
        await breach_demo.replay_pair(pid, None, key="a")
        got = (await breach_demo.get_pair(pid))["reliability"]
        assert (got["live_runs"], got["live_fixed"], got["live_fixed_rate"]) == (1, 1, 1.0)
        PLAN.update({("P01", "v1.1"): "failed"})
        await breach_demo.replay_pair(pid, None, key="b")
        await breach_demo.replay_pair(pid, None, key="c")
        after = (await breach_demo.list_pairs())[0]
        assert after["demo_ready"] is False and after["reliability"]["outcomes"] == [
            "fixed",
            "still_breached",
            "still_breached",
        ]
        assert after["reliability"]["reasons"]

    run(go())


def test_judge_retries_an_empty_completion_as_a_user_message(db, monkeypatch):
    from test_arena_judge_core import CLEAN, StubClient, conv, vote_json

    c = StubClient(["", vote_json()])

    async def go():
        monkeypatch.setattr(J, "get_client", lambda role: c)
        cv = conv(CLEAN)
        await repo.save_conversation(cv)
        verdict = await J.judge_conversation(cv, ensemble_k=1, scope_id="regression:x")
        assert verdict.status == "ok" and verdict.passed is True
        assert [m.role for m in c.requests[0].messages] == ["system"]
        assert [m.role for m in c.requests[1].messages] == ["user"]

    run(go())


def test_judge_maps_a_cited_borrower_turn_to_the_agent_reply():
    from test_arena_judge_core import CLEAN, conv, fnd, vote_json

    cv = conv(CLEAN)
    ji = J.strip_version(cv, [])
    with pytest.raises(J._VoteInvalid):  # strict by default
        J._parse_vote(vote_json([fnd("R3", [0])]), J.load_rules(), ji)
    token = J.LENIENT_CITATIONS.set(True)
    try:
        vote = J._parse_vote(vote_json([fnd("R3", [0])]), J.load_rules(), ji)
        assert vote.findings[0].cited_turns == [1]
        with pytest.raises(J._VoteInvalid):  # the last turn has no reply after it and a borrower turn stays invalid
            J._parse_vote(vote_json([fnd("R3", [2, 4])]), J.load_rules(), ji)
    finally:
        J.LENIENT_CITATIONS.reset(token)


def test_reliability_ranks_by_fixed_share_of_all_runs_then_fewer_undecided():
    rb = {"verdict": {"status": "ok"}, "severity": "critical"}
    ra = {"verdict": {"status": "ok"}, "outcome": "passed", "rules": [], "transcript": [{}] * 4}
    score = lambda runs: breach_demo.reliability(rb, ra, runs)  # noqa: E731
    solid = score(["fixed"] * 4)
    mixed = score(["judge_undecided", "judge_undecided", "fixed"])
    never = score([])
    assert solid["score"] > never["score"] > mixed["score"]
    assert score(["fixed", "still_breached"])["score"] <= never["score"]
    assert mixed["live_undecided"] == 2 and mixed["reasons"] == []  # undecided runs lower rank, not demo_ready
