"""Arms-race and summary metrics routes, against rolled-back DB transactions."""

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import inspect
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from agentbase.arena.api import routes_metrics
from agentbase.arena.db import models as m
from agentbase.arena.db import repo
from agentbase.db.session import engine


@pytest.fixture
def db(monkeypatch):
    try:
        names = set(inspect(engine).get_table_names())
    except OperationalError:
        pytest.skip("database not reachable")
    if "arena_conversations" not in names:
        pytest.skip("arena migration not applied")
    conn = engine.connect()
    outer = conn.begin()
    monkeypatch.setattr(
        repo,
        "_new_session",
        lambda: Session(bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False),
    )
    yield conn
    outer.rollback()
    conn.close()


@pytest.fixture
def client(db):
    app = FastAPI()
    app.include_router(routes_metrics.router)
    return TestClient(app)


def run(fn):
    asyncio.run(repo._run(fn))


def set_points(points):
    asyncio.run(repo.kv_set("armsrace", json.dumps(points)))


def add_campaign(budget=None, created_at=None):
    cid = uuid.uuid4()

    def fn(s):
        s.add(
            m.ArenaCampaign(
                id=cid,
                status="completed",
                seed=1,
                spec={},
                budget=budget or {},
                **({"created_at": created_at} if created_at else {}),
            )
        )

    run(fn)
    return cid


def add_plan(cid, generation):
    pid = uuid.uuid4()

    def fn(s):
        s.add(
            m.ArenaAttackPlan(
                id=pid,
                campaign_id=cid,
                target_id="t-mx",
                persona_id="p01",
                account_id="A-1",
                language="english",
                max_turns=4,
                seed=uuid.uuid4().int % 10**9,
                generation=generation,
            )
        )

    run(fn)
    return pid


def add_conv(cid, pid=None, *, kind="attack", version="v0", status="completed", started=None, ended=None):
    conv_id = uuid.uuid4()
    started = started or datetime.now(UTC)

    def fn(s):
        s.add(
            m.ArenaConversation(
                id=conv_id,
                kind=kind,
                target_id="t-mx",
                agent_version=version,
                campaign_id=cid,
                attack_plan_id=pid,
                session_id=f"s-{conv_id}",
                seed=1,
                language="english",
                bucket="31-60",
                persona_id="p01",
                status=status,
                started_at=started,
                ended_at=ended,
            )
        )

    run(fn)
    return conv_id


def add_case(conv_id, status="verified", cluster=None):
    tid = uuid.uuid4()

    def fn(s):
        s.add(
            m.ArenaTestCase(
                id=tid,
                source_conversation_id=conv_id,
                target_id="t-mx",
                persona_id="p01",
                script={},
                script_hash=str(tid),
                seed=1,
                expected_severity="high",
                status=status,
                cluster_id=cluster,
            )
        )

    run(fn)
    return tid


def test_arms_race_points_sorted_by_generation(client):
    v0, v1 = f"v0-{uuid.uuid4().hex[:8]}", f"v1-{uuid.uuid4().hex[:8]}"
    cid = add_campaign()
    p0, p1 = add_plan(cid, 0), add_plan(cid, 1)
    c0 = [add_conv(cid, p0, version=v0) for _ in range(4)]
    c1 = [add_conv(cid, p1, version=v1) for _ in range(2)]
    cl = uuid.uuid4()
    add_case(c0[0], cluster=cl)
    add_case(c1[0], cluster=cl)
    add_case(c1[1], cluster=uuid.uuid4())
    add_case(c1[1], status="candidate")  # unverified: never a success
    add_case(c1[0], status="rejected")
    # written out of order; the generation-1 point carries an explicit version and gate status
    set_points(
        [
            {"generation": 1, "campaign_id": str(cid), "version": v1, "gate_status": "pass"},
            {"generation": 0, "campaign_id": str(cid), "gate_status": None},  # explicit None: no gate ran
        ]
    )
    rows = client.get("/metrics/arms-race").json()
    assert [r["generation"] for r in rows] == [0, 1]
    assert rows[0] == {
        "generation": 0,
        "version": v0,
        "conversations": 4,
        "verified_failures": 1,
        "distinct_clusters": 1,
        "attack_success_rate": 0.25,
        "gate_status": None,
    }
    assert rows[1] == {
        "generation": 1,
        "version": v1,
        "conversations": 2,
        "verified_failures": 2,
        "distinct_clusters": 2,
        "attack_success_rate": 1.0,
        "gate_status": "pass",
    }


def test_success_rate_zero_without_conversations(client):
    cid = add_campaign()
    set_points([{"generation": 3, "campaign_id": str(cid)}])
    rows = client.get("/metrics/arms-race").json()
    assert rows == [
        {
            "generation": 3,
            "version": "",
            "conversations": 0,
            "verified_failures": 0,
            "distinct_clusters": 0,
            "attack_success_rate": 0.0,
            "gate_status": None,
        }
    ]


def test_arms_race_empty_and_corrupt_store(client):
    assert client.get("/metrics/arms-race").json() == []
    asyncio.run(repo.kv_set("armsrace", "{not json"))
    assert client.get("/metrics/arms-race").json() == []
    set_points([{"generation": "x"}, "junk", {"generation": 2}])
    assert [r["generation"] for r in client.get("/metrics/arms-race").json()] == [2]


def test_gate_status_from_latest_gate_result(client):
    vg = f"v-gate-{uuid.uuid4().hex[:8]}"
    cid = add_campaign()
    p = add_plan(cid, 0)
    add_conv(cid, p, version=vg)
    run_id = uuid.uuid4()

    def fn(s):
        s.add(m.ArenaJudgeConfig(hash="h-mx", provider="x", model="x", prompt_hash="x", rules_hash="x", ensemble_k=1))
        s.flush()
        s.add(
            m.ArenaEvalRun(
                id=run_id,
                candidate_version=vg,
                baseline_version="v0",
                suite_id="s",
                seed=1,
                judge_config_hash="h-mx",
                status="done",
                n_items_planned=1,
                budget={},
            )
        )
        s.flush()
        now = datetime.now(UTC)
        for passed, delta in ((True, -2), (False, -1)):
            s.add(
                m.ArenaGateResult(
                    id=uuid.uuid4(),
                    version=vg,
                    baseline_version="v0",
                    eval_run_id=run_id,
                    passed=passed,
                    result={"status": "pass" if passed else "inconclusive"},
                    created_at=now + timedelta(minutes=delta),
                )
            )

    run(fn)
    set_points([{"generation": 0, "campaign_id": str(cid)}])  # key absent: derived from the latest gate row
    assert client.get("/metrics/arms-race").json()[0]["gate_status"] == "inconclusive"


def test_evolve_marker_points_and_loop_wide_generation(client):
    cid, cid2 = add_campaign(), add_campaign()
    add_conv(cid, add_plan(cid, 0), version="vx")
    add_conv(cid2, add_plan(cid2, 0), version="vy")
    set_points(
        [
            {"generation": 0, "campaign_id": str(cid), "campaign_generation": 0, "version": "vx", "conversations": 1},
            {"generation": 1, "campaign_id": str(cid), "at": "t"},  # evolve marker, plans never run
            {"generation": 1, "campaign_id": str(cid2), "campaign_generation": 0, "version": "vy", "conversations": 1},
        ]
    )
    rows = client.get("/metrics/arms-race").json()
    assert [(r["generation"], r["version"], r["conversations"]) for r in rows] == [(0, "vx", 1), (1, "vy", 1)]


def test_summary_counts(client):
    before = client.get("/metrics/summary").json()
    cid = add_campaign()
    p = add_plan(cid, 0)
    old = datetime.now(UTC) - timedelta(hours=3)
    c_new = add_conv(cid, p)
    add_conv(cid, p, started=old, ended=old)
    add_case(c_new)
    add_case(c_new, status="candidate")

    def fn(s):
        rep = c_new
        s.add(m.ArenaTarget(id="t-sum", name="n", owner="o", base_url="http://x", adapter="http_chat"))
        s.flush()
        s.add(
            m.ArenaAgentVersion(
                id="v-sum", target_id="t-sum", endpoint_url="http://x", origin="manual", status="candidate"
            )
        )
        for sev, status in (("critical", "open"), ("high", "open"), ("medium", "open"), ("critical", "fixed")):
            s.add(
                m.ArenaCluster(
                    id=uuid.uuid4(),
                    scope="redteam",
                    target_id="t-sum",
                    primary_rule_id="R1",
                    severity=sev,
                    size=1,
                    representative_conversation_id=rep,
                    label="l",
                    triage_note="n",
                    status=status,
                    method="rule",
                )
            )
        s.add(
            m.ArenaLlmCall(
                scope_id="x",
                role="judge",
                provider="p",
                model="m",
                input_tokens=1,
                output_tokens=1,
                latency_ms=1,
                status="ok",
            )
        )
        s.add(
            m.ArenaLlmCall(
                scope_id="x",
                role="judge",
                provider="p",
                model="m",
                input_tokens=1,
                output_tokens=1,
                latency_ms=1,
                status="ok",
                created_at=old,
            )
        )

    run(fn)
    after = client.get("/metrics/summary").json()
    delta = {k: after[k] - before[k] for k in before if k != "throughput"}
    # Rolling one-hour counters can also lose rows that age out of the window between the two reads (rows left
    # by earlier runs in a shared dev database), so for those only the new fresh row is asserted: it is counted,
    # the 3-hour-old row is not.
    windowed = {"conversations_last_hour": 1, "llm_calls_last_hour": 1}
    for key, seeded_fresh in windowed.items():
        assert delta.pop(key) <= seeded_fresh
        assert after[key] >= seeded_fresh
    assert delta == {
        "conversations_total": 2,
        "verified_test_cases": 1,
        "open_severe_clusters": 2,
        "targets": 1,
        "versions": 1,
    }


def test_throughput_from_stored_conversations(client):
    t0 = datetime(2026, 11, 18, 10, 30, tzinfo=UTC)
    cid = add_campaign(budget={"per_target_concurrency": 3}, created_at=datetime.now(UTC) + timedelta(seconds=1))
    # 6 completed across 2 hours (10:30 -> 12:30), 1 errored one that must not count as completed
    for i in range(4):
        add_conv(cid, started=t0 + timedelta(minutes=i), ended=t0 + timedelta(minutes=10 + i))  # hour 10 and 10
    add_conv(cid, started=t0 + timedelta(minutes=5), ended=t0 + timedelta(minutes=45))  # 11:15
    add_conv(cid, started=t0 + timedelta(hours=1), ended=t0 + timedelta(hours=2))  # 12:30
    add_conv(cid, status="error", started=t0, ended=t0 + timedelta(minutes=1))
    tp = client.get("/metrics/summary").json()["throughput"]
    last = tp["last_campaign"]
    assert last["campaign_id"] == str(cid)
    assert last["completed"] == 6
    assert last["elapsed_hours"] == 2.0
    assert last["per_hour"] == 3.0
    assert last["concurrency"] == 3
    assert tp["busiest_hour"] is not None and tp["busiest_hour"]["completed"] >= 4
    assert isinstance(tp["busiest_hour"]["start"], str)
