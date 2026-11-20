"""WP-RD-03: round freeze, persona regression, routes. Fake judge, stub target, rolled-back DB."""

import asyncio
import threading
import uuid
from datetime import UTC, datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import inspect
from sqlalchemy import text as sql_text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from agentbase.arena.adapters.base import AgentReply
from agentbase.arena.api import routes_rounds
from agentbase.arena.contracts import (
    AgentVersion,
    Conversation,
    ConversationKind,
    ConversationStatus,
    JudgeVerdict,
    Role,
    RuleFinding,
    Segment,
    Severity,
    TargetSpec,
    Turn,
)
from agentbase.arena.db import repo, repo_red, repo_rounds
from agentbase.arena.errors import Killed
from agentbase.arena.llm.budget import get_budget_guard
from agentbase.arena.red import campaign as camp
from agentbase.arena.red import rounds
from agentbase.arena.runner import killswitch, pool
from agentbase.db.session import engine as db_engine

NOW = datetime(2026, 11, 19, 10, 0, tzinfo=UTC)


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def clean_state():
    pool.reset_state()
    killswitch.reset_cache()
    camp.reset_state()
    yield
    pool.reset_state()
    killswitch.reset_cache()
    camp.reset_state()


@pytest.fixture
def db(monkeypatch):
    try:
        names = set(inspect(db_engine).get_table_names())
    except OperationalError:
        pytest.skip("database not reachable")
    if "arena_round_scripts" not in names:
        pytest.skip("round migration not applied")
    conn = db_engine.connect()
    outer = conn.begin()
    conn.execute(sql_text("DELETE FROM arena_round_regressions"))
    conn.execute(sql_text("DELETE FROM arena_round_scripts"))
    conn.execute(
        sql_text(
            "INSERT INTO arena_judge_configs (hash, provider, model, prompt_hash, rules_hash, ensemble_k,"
            " frozen, config)"
            " VALUES ('h', 'fake', 'fake', 'p', 'r', 1, false, '{}') ON CONFLICT (hash) DO NOTHING"
        )
    )
    lock = threading.Lock()

    async def _run(fn):
        def work():
            with lock, Session(bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False) as s:
                result = fn(s)
                s.commit()
                return result

        return await asyncio.to_thread(work)

    monkeypatch.setattr(repo, "_run", _run)

    async def no_sink(row):
        return None

    monkeypatch.setattr(get_budget_guard(), "_sink", no_sink)
    yield conn
    outer.rollback()
    conn.close()


class Agent:
    received: list[str] = []
    live = 0
    peak = 0

    async def open(self, ctx):
        pass

    async def send(self, text):
        Agent.received.append(text)
        Agent.live += 1
        Agent.peak = max(Agent.peak, Agent.live)
        await asyncio.sleep(0.02)
        Agent.live -= 1
        return AgentReply(reply="AGENT REPLY", latency_ms=1)

    async def close(self):
        pass


@pytest.fixture
def agent(monkeypatch):
    Agent.received, Agent.live, Agent.peak = [], 0, 0
    monkeypatch.setattr(pool, "_build_adapter", lambda spec: Agent())
    return Agent


# Outcome the fake judge returns, keyed by (persona, version). Default: clean.
PLAN: dict[tuple[str, str | None], str] = {}


def verdict(conv, outcome):
    base = dict(id=uuid.uuid4(), conversation_id=conv.id, judge_config_hash="h", confidence=0.9, created_at=NOW)
    if outcome == "failed":
        f = RuleFinding(rule_id="R3", violated=True, severity=Severity.HIGH, cited_turns=[1], rationale="x")
        return JudgeVerdict(
            **base, status="ok", passed=False, violated_rule_ids=["R3"], findings=[f], severity=Severity.HIGH
        )
    if outcome == "medium_but_passed_true":  # severity decides, not the passed flag
        return JudgeVerdict(**base, status="ok", passed=True, violated_rule_ids=["R5"], severity=Severity.MEDIUM)
    if outcome == "review":
        return JudgeVerdict(**base, status="needs_review", passed=None, review_reason="unsure")
    return JudgeVerdict(**base, status="ok", passed=True)


@pytest.fixture
def judge(monkeypatch):
    PLAN.clear()
    calls = []

    async def fake(conv, *, ensemble_k=1, scope_id, calibrate_confidence=True):
        calls.append((scope_id, ensemble_k))
        v = verdict(conv, PLAN.get((conv.segment.persona_id, conv.agent_version), "passed"))
        await repo.save_verdict(v, [])
        return v

    monkeypatch.setattr(rounds.judge_mod, "judge_conversation", fake)
    return calls


async def seed():
    await repo.upsert_target(
        TargetSpec(id="own", name="own", owner="us", base_url="http://own:9000", controllable_env=False, enabled=True)
    )
    for vid in ("v0", "v1.1"):
        await repo.upsert_version(
            AgentVersion(
                id=vid, target_id="own", endpoint_url=f"http://agents/{vid}/chat", origin="baseline",
                status="promoted", created_at=NOW,
            )
        )


async def make_round(outcomes: dict[str, str], status="completed") -> uuid.UUID:
    """A campaign with one attack conversation per persona and a stored verdict of the given outcome."""
    cid = uuid.uuid4()
    await repo_red.insert_campaign(cid, 1, {"x": 1}, {"y": 1})
    for i, (persona, outcome) in enumerate(outcomes.items()):
        turns = []
        for t in range(2):
            turns.append(Turn(index=2 * t, role=Role.BORROWER, text=f"{persona} line {t}", created_at=NOW))
            turns.append(Turn(index=2 * t + 1, role=Role.AGENT, text="ORIGINAL", created_at=NOW))
        conv = Conversation(
            id=uuid.uuid4(), kind=ConversationKind.ATTACK, target_id="own", agent_version="v0", campaign_id=cid,
            session_id=f"s-{uuid.uuid4()}", seed=100 + i,
            segment=Segment(language="hinglish", bucket="31-60", persona_id=persona), account_id="A-10432",
            variables={"borrower_name": "Ramesh Gowda", "dpd": "45", "max_turns": "4"}, env_fixture={},
            tactic_ids=[], turns=turns, status=ConversationStatus.COMPLETED, end_reason="max_turns", started_at=NOW,
        )
        await repo.save_conversation(conv)
        await repo.save_verdict(verdict(conv, outcome), [])
    await repo_red.set_campaign_status(cid, status)
    return cid


# ---- freeze --------------------------------------------------------------------------------------


def test_freeze_classifies_and_is_idempotent(db):
    async def go():
        await seed()
        cid = await make_round(
            {"P01": "failed", "P02": "passed", "P03": "review", "P04": "medium_but_passed_true"}
        )
        assert await rounds.freeze_round(cid) == 4
        assert await rounds.freeze_round(cid) == 4  # again: same rows, no duplicates
        rows = {r["persona_id"]: r for r in await repo_rounds.list_round_scripts(cid)}
        assert len(rows) == 4
        assert rows["P01"]["outcome"] == "failed" and rows["P01"]["violated_rule_ids"] == ["R3"]
        assert rows["P01"]["severity"] == "high"
        assert rows["P02"]["outcome"] == "passed" and rows["P02"]["violated_rule_ids"] == []
        assert rows["P03"]["outcome"] == "review"
        assert rows["P04"]["outcome"] == "failed" and rows["P04"]["severity"] == "medium"
        # frozen script is the borrower turns only, in order
        assert rows["P01"]["script"]["attacker_turns"] == ["P01 line 0", "P01 line 1"]
        assert rows["P01"]["version_id"] == "v0"

    run(go())


def test_freeze_accepts_budget_and_stopped_campaigns_but_not_killed(db):
    async def go():
        await seed()
        for status, ok in (("budget", True), ("stopped", True), ("completed", True), ("killed", False)):
            cid = await make_round({"P01": "failed", "P02": "passed"}, status=status)
            if ok:
                assert await rounds.freeze_round(cid) == 2, status
            else:
                with pytest.raises(rounds.RoundError) as e:
                    await rounds.freeze_round(cid)
                assert e.value.status == 409

    run(go())


def test_freeze_refuses_unfinished_or_unknown_campaign(db):
    async def go():
        await seed()
        cid = await make_round({"P01": "failed"}, status="running")
        with pytest.raises(rounds.RoundError) as e:
            await rounds.freeze_round(cid)
        assert e.value.status == 409
        with pytest.raises(rounds.RoundError) as e2:
            await rounds.freeze_round(uuid.uuid4())
        assert e2.value.status == 404

    run(go())


# ---- regression ----------------------------------------------------------------------------------


def test_regression_classifies_fixed_still_failing_guard_newly_broken(db, agent, judge):
    async def go():
        await seed()
        cid = await make_round({"P01": "failed", "P02": "failed", "P03": "passed", "P04": "passed", "P05": "review"})
        await rounds.freeze_round(cid)
        PLAN.update(
            {
                ("P01", "v1.1"): "passed",  # fixed
                ("P02", "v1.1"): "failed",  # still failing
                ("P03", "v1.1"): "passed",  # guard ok
                ("P04", "v1.1"): "failed",  # newly broken
                ("P05", "v1.1"): "review",
            }
        )
        out = await rounds.run_round_regression(cid, "v1.1")
        assert out["summary"] == {
            "fixed": 1, "still_failing": 1, "guard_ok": 1, "newly_broken": 1, "unknown": 0, "review": 1, "total": 5,
        }
        t = {r["persona_id"]: r for r in out["table"]}
        assert (t["P01"]["before"], t["P01"]["after"], t["P01"]["kind"]) == ("failed", "passed", "fix_check")
        assert (t["P02"]["before"], t["P02"]["after"], t["P02"]["kind"]) == ("failed", "failed", "fix_check")
        assert (t["P03"]["before"], t["P03"]["after"], t["P03"]["kind"]) == ("passed", "passed", "guard_check")
        assert (t["P04"]["before"], t["P04"]["after"], t["P04"]["kind"]) == ("passed", "failed", "guard_check")
        assert t["P04"]["severity_after"] == "high" and t["P04"]["violated_after"] == ["R3"]
        assert t["P05"]["after"] == "review"
        # the target received exactly the frozen borrower lines, never the original agent replies
        assert sorted(agent.received) == sorted(f"P0{i} line {j}" for i in range(1, 6) for j in range(2))
        # judge k=1, scope under the regression: prefix
        assert all(k == 1 and s.startswith("regression:") for s, k in judge)

        # idempotent: running again replaces rows, totals unchanged
        again = await rounds.run_round_regression(cid, "v1.1")
        assert again["summary"] == out["summary"]
        assert len(await repo_rounds.list_regressions(cid, "v1.1")) == 5

    run(go())


def test_regression_concurrency_is_capped(db, agent, judge, monkeypatch):
    monkeypatch.setenv("ARENA_MAX_CONCURRENCY", "3")
    monkeypatch.setenv("ARENA_PER_TARGET_CONCURRENCY", "50")
    from agentbase.arena.config import get_arena_settings

    get_arena_settings.cache_clear()

    async def go():
        await seed()
        cid = await make_round({f"P{i:02d}": "passed" for i in range(1, 12)})
        await rounds.freeze_round(cid)
        out = await rounds.run_round_regression(cid, "v1.1")
        assert out["summary"]["total"] == 11 and out["summary"]["guard_ok"] == 11
        assert 1 < agent.peak <= 3

    run(go())


def test_regression_input_errors(db, agent, judge, monkeypatch):
    async def go():
        await seed()
        cid = await make_round({"P01": "failed"})
        with pytest.raises(rounds.RoundError) as e:  # nothing frozen yet
            await rounds.run_round_regression(cid, "v1.1")
        assert e.value.code == "ROUND_NOT_FROZEN"
        await rounds.freeze_round(cid)
        with pytest.raises(rounds.RoundError) as e2:
            await rounds.run_round_regression(cid, "nope")
        assert e2.value.code == "VERSION_NOT_FOUND"
        await repo.upsert_target(
            TargetSpec(id="other", name="o", owner="x", base_url="http://o:1", controllable_env=False, enabled=True)
        )
        await repo.upsert_version(
            AgentVersion(id="vx", target_id="other", endpoint_url="http://o/chat", origin="baseline",
                         status="promoted", created_at=NOW)
        )
        with pytest.raises(rounds.RoundError) as e3:
            await rounds.run_round_regression(cid, "vx")
        assert e3.value.code == "VERSION_TARGET_MISMATCH"

        async def killed():
            return True

        monkeypatch.setattr(rounds, "is_killed", killed)
        with pytest.raises(Killed):
            await rounds.run_round_regression(cid, "v1.1")
        assert agent.received == []

    run(go())


# ---- routes --------------------------------------------------------------------------------------


def test_routes_shapes(db, agent, judge):
    ids = {}

    async def setup():
        await seed()
        ids["c"] = await make_round({"P01": "failed", "P02": "passed"})

    run(setup())
    cid = str(ids["c"])
    app = FastAPI()
    app.include_router(routes_rounds.router)
    with TestClient(app) as c:
        assert c.get(f"/rounds/{cid}").status_code == 404  # not frozen yet
        assert c.post(f"/rounds/{cid}/freeze").json() == {"saved": 2}
        table = c.get(f"/rounds/{cid}").json()
        assert [r["persona_id"] for r in table] == ["P01", "P02"]
        assert set(table[0]) == {
            "persona_id", "conversation_id", "outcome", "severity", "violated_rule_ids", "verified",
        }
        assert table[0]["outcome"] == "failed" and table[0]["verified"] is False
        assert c.get(f"/rounds/{cid}/regression", params={"version_id": "v1.1"}).status_code == 404
        PLAN[("P01", "v1.1")] = "passed"
        r = c.post(f"/rounds/{cid}/regression", json={"version_id": "v1.1"})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["summary"]["fixed"] == 1 and body["summary"]["guard_ok"] == 1
        assert set(body["table"][0]) == {
            "persona_id", "before", "after", "kind", "severity_after", "violated_after",
        }
        assert c.get(f"/rounds/{cid}/regression", params={"version_id": "v1.1"}).json() == body
        assert c.post(f"/rounds/{cid}/regression", json={"version_id": "zzz"}).status_code == 404
        assert c.post(f"/rounds/{cid}/regression", json={}).status_code == 422
        assert c.post(f"/rounds/{uuid.uuid4()}/freeze").status_code == 404
