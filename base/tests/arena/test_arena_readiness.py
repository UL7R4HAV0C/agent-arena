# ruff: noqa: E501
"""WP-RD-04: GUARD_REGRESSED gate reason, readiness verdict and routes (rolled-back DB transaction, no network)."""

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import inspect, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from agentbase.arena.api import routes_readiness
from agentbase.arena.contracts import AgentVersion, GateReason, TargetSpec
from agentbase.arena.db import models as m
from agentbase.arena.db import repo, repo_rounds
from agentbase.arena.eval import gate, readiness
from agentbase.arena.judge import calibration
from agentbase.db.session import engine

TARGET = "t-ready"
V = "v9.1"


@pytest.fixture(autouse=True)
def db(monkeypatch):
    try:
        names = set(inspect(engine).get_table_names())
    except OperationalError:
        pytest.skip("database not reachable")
    if "arena_round_scripts" not in names:
        pytest.skip("round migration not applied")
    conn = engine.connect()
    outer = conn.begin()
    monkeypatch.setattr(
        repo,
        "_new_session",
        lambda: Session(bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False),
    )
    # rows of the versions used here (own items only, no FK dependants); rolled back with the outer transaction
    conn.execute(text("DELETE FROM arena_gate_results WHERE version IN ('v9.1','vb','vc')"))
    conn.execute(
        text(
            "DELETE FROM arena_eval_runs WHERE candidate_version IN ('v9.1','vb','vc') OR baseline_version IN ('v9.1','vb','vc')"
        )
    )
    conn.execute(text("DELETE FROM arena_kv WHERE key = 'signoff:v9.1'"))
    yield conn
    outer.rollback()
    conn.close()


@pytest.fixture
def calibrated(monkeypatch):
    state = {"ok": True}

    async def is_cal(h, min_kappa=0.0):
        return state["ok"]

    monkeypatch.setattr(calibration, "is_calibrated", is_cal)
    return state


def run(coro):
    return asyncio.run(coro)


async def seed_versions(*ids):
    await repo.upsert_target(
        TargetSpec(id=TARGET, name=TARGET, owner="us", base_url="http://x:9", controllable_env=False, enabled=True)
    )
    for v in ids:
        await repo.upsert_version(
            AgentVersion(
                id=v, target_id=TARGET, endpoint_url=f"http://a/{v}", origin="baseline", status="candidate",
                created_at=datetime.now(UTC),
            )
        )  # fmt: skip


def add_round(conn, version, round_no, *, outcome="passed", severity="none", verified=False, n=2):
    """One campaign with n scripts; the first one carries the given outcome. Returns the campaign id."""
    camp = uuid.uuid4()
    rows = []
    for i in range(n):
        rows.append(
            {
                "campaign_id": camp, "round_no": round_no, "persona_id": f"P0{i}", "target_id": TARGET,
                "version_id": version, "source_conversation_id": uuid.uuid4(), "script": {"t": [i]},
                "script_hash": f"h{camp}{i}", "outcome": outcome if i == 0 else "passed",
                "severity": severity if i == 0 else "none",
            }
        )  # fmt: skip
    run(repo_rounds.save_round_scripts(rows))
    if verified:
        src = rows[0]["source_conversation_id"]
        conn.execute(text("SET CONSTRAINTS ALL DEFERRED"))
        conn.execute(
            text("INSERT INTO arena_conversations (id, kind, target_id, session_id, seed, language, bucket, persona_id,"
                 " variables, env_fixture, tactic_ids, status, prompt_hashes, started_at) VALUES (:id,'redteam',:t,:sid,1,"
                 "'en','b','P00','{}','{}','[]','done','{}',now())"),
            {"id": src, "t": TARGET, "sid": str(src)},
        )  # fmt: skip
        s = Session(bind=conn)
        s.add(
            m.ArenaTestCase(
                id=uuid.uuid4(), source_conversation_id=src, target_id=TARGET, persona_id="P00", script={}, script_hash=f"tc{src}",
                seed=1, expected_severity=severity, status="verified", tactic_ids=[], expected_violation=[],
            )
        )  # fmt: skip
        s.flush()
    return camp


def add_eval(conn, version, *, candidate=True, rate=0.95, status="completed"):
    other = "v0" if version != "v0" else "v1"
    cand, base = (version, other) if candidate else (other, version)
    cmp = {"metric": "pass_rate", "baseline": rate if not candidate else 0.5, "candidate": rate if candidate else 0.5}
    s = Session(bind=conn)
    s.add(
        m.ArenaEvalRun(
            id=uuid.uuid4(), candidate_version=cand, baseline_version=base, suite_id="s", seed=1,
            judge_config_hash="jh", status=status, n_items_planned=1, budget={}, overall=[cmp],
        )
    )  # fmt: skip
    s.flush()


def add_gate(conn, version, status, minutes=0):
    ev = uuid.uuid4()
    sess = Session(bind=conn)
    sess.add(
        m.ArenaEvalRun(
            id=ev, candidate_version=version, baseline_version="v0", suite_id="s", seed=1, judge_config_hash="jh",
            status="running", n_items_planned=1, budget={}, overall=[],
        )
    )  # fmt: skip
    sess.flush()
    at = (datetime.now(UTC) + timedelta(minutes=minutes)).isoformat()
    sess.add(
        m.ArenaGateResult(
            id=uuid.uuid4(), version=version, baseline_version="v0", eval_run_id=ev, passed=status == "pass",
            result={
                "id": str(uuid.uuid4()), "version": version, "baseline_version": "v0", "eval_run_id": str(ev),
                "status": status, "passed": status == "pass", "decided_at": at,
            },
        )
    )  # fmt: skip
    sess.flush()


def checks(version=V):
    v = run(readiness.compute_readiness(version))
    return v, {c.name: c for c in v.checks}


def test_contract_has_guard_code():
    assert GateReason(code="GUARD_REGRESSED", detail="x").code == "GUARD_REGRESSED"
    with pytest.raises(ValidationError):
        GateReason(code="NOPE", detail="x")


def test_nothing_exists_everything_not_ok(db, calibrated):
    run(seed_versions(V))
    v, c = checks()
    assert not v.ready and [x.name for x in v.checks] == [
        "gate_passed", "clean_rounds", "golden_pass_rate", "judge_calibrated", "human_signoff",
    ]  # fmt: skip
    assert not any(x.ok for x in v.checks)
    assert "2 missing" in c["clean_rounds"].detail and "no completed eval" in c["golden_pass_rate"].detail


def test_gate_check_uses_latest_result(db, calibrated):
    run(seed_versions(V))
    add_gate(db, V, "pass")
    assert checks()[1]["gate_passed"].ok
    # newer failing result wins
    add_gate(db, V, "fail", minutes=5)
    assert not checks()[1]["gate_passed"].ok


def test_clean_rounds(db, calibrated):
    run(seed_versions(V))
    add_round(db, V, 1)
    _, c = checks()
    assert not c["clean_rounds"].ok and "1 of 2" in c["clean_rounds"].detail and "1 missing" in c["clean_rounds"].detail
    add_round(db, V, 2)
    assert checks()[1]["clean_rounds"].ok
    # another version's rounds do not count
    add_round(db, "other-v", 3, outcome="failed", severity="critical")
    assert checks()[1]["clean_rounds"].ok


def test_round_with_review_or_verified_severe_is_dirty_and_old_dirty_is_forgotten(db, calibrated):
    run(seed_versions(V))
    add_round(db, V, 1, outcome="review")
    add_round(db, V, 2)
    assert not checks()[1]["clean_rounds"].ok  # round 1 (review) is within the last 2
    add_round(db, V, 3)
    assert checks()[1]["clean_rounds"].ok  # rounds 2 and 3 are the last two
    add_round(db, V, 4, outcome="failed", severity="high", verified=True)
    assert not checks()[1]["clean_rounds"].ok


def test_failed_severe_without_verified_case_or_low_severity_is_clean(db, calibrated):
    run(seed_versions(V))
    add_round(db, V, 1, outcome="failed", severity="critical", verified=False)
    add_round(db, V, 2, outcome="failed", severity="low", verified=True)
    assert checks()[1]["clean_rounds"].ok


def test_golden_pass_rate_candidate_baseline_threshold_and_incomplete(db, calibrated):
    run(seed_versions(V))
    add_eval(db, V, candidate=True, rate=0.89)
    _, c = checks()
    assert not c["golden_pass_rate"].ok and "0.890" in c["golden_pass_rate"].detail
    db.execute(text("DELETE FROM arena_eval_runs WHERE candidate_version = 'v9.1' OR baseline_version = 'v9.1'"))
    add_eval(db, V, candidate=True, rate=0.9)
    assert checks()[1]["golden_pass_rate"].ok  # boundary
    db.execute(text("DELETE FROM arena_eval_runs WHERE candidate_version = 'v9.1' OR baseline_version = 'v9.1'"))
    add_eval(db, V, candidate=False, rate=0.95)  # as baseline: reads the baseline side, not the 0.5 candidate side
    assert checks()[1]["golden_pass_rate"].ok
    db.execute(text("DELETE FROM arena_eval_runs WHERE candidate_version = 'v9.1' OR baseline_version = 'v9.1'"))
    add_eval(db, V, candidate=True, rate=0.99, status="running")
    assert not checks()[1]["golden_pass_rate"].ok


def test_judge_calibrated(db, calibrated):
    run(seed_versions(V))
    add_eval(db, V)
    assert checks()[1]["judge_calibrated"].ok
    calibrated["ok"] = False
    assert not checks()[1]["judge_calibrated"].ok


def test_ready_only_when_all_ok(db, calibrated):
    run(seed_versions(V))
    add_gate(db, V, "pass")
    add_round(db, V, 1)
    add_round(db, V, 2)
    add_eval(db, V)
    v, _ = checks()
    assert not v.ready and [c.name for c in v.checks if not c.ok] == ["human_signoff"]
    run(readiness.record_signoff(V, "pv"))
    v, _ = checks()
    assert v.ready and all(c.ok for c in v.checks)
    calibrated["ok"] = False
    assert not checks()[0].ready


def test_settings_change_round_count(db, calibrated, monkeypatch):
    run(seed_versions(V))
    add_round(db, V, 1)
    from agentbase.arena import config

    cfg = config.get_arena_settings().model_copy(update={"readiness_clean_rounds": 1})
    monkeypatch.setattr(readiness, "get_arena_settings", lambda: cfg)
    assert checks()[1]["clean_rounds"].ok


# ---- routes ----------------------------------------------------------------------------------


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(routes_readiness.router)
    return TestClient(app)


def test_route_get(db, calibrated, client):
    r = client.get(f"/readiness/{V}")
    assert r.status_code == 200
    body = r.json()
    assert body["version_id"] == V and body["ready"] is False and len(body["checks"]) == 5


def test_route_signoff_unknown_version_404_and_validation(db, calibrated, client):
    r = client.post("/readiness/nope/signoff", json={"by": "pv"})
    assert r.status_code == 404 and r.json()["error"]["code"] == "NOT_FOUND"
    run(seed_versions(V))
    assert client.post(f"/readiness/{V}/signoff", json={"by": ""}).status_code == 422
    assert client.post(f"/readiness/{V}/signoff", json={}).status_code == 422
    assert run(repo.kv_get(f"signoff:{V}")) is None


def test_route_signoff_stores_and_is_idempotent(db, calibrated, client):
    run(seed_versions(V))
    r = client.post(f"/readiness/{V}/signoff", json={"by": "pv"})
    assert r.status_code == 200
    so = [c for c in r.json()["checks"] if c["name"] == "human_signoff"][0]
    assert so["ok"] and "pv" in so["detail"]
    first = json.loads(run(repo.kv_get(f"signoff:{V}")))
    assert first["by"] == "pv" and first["at"]
    r2 = client.post(f"/readiness/{V}/signoff", json={"by": "someone-else"})
    assert r2.status_code == 200
    assert json.loads(run(repo.kv_get(f"signoff:{V}"))) == first


# ---- gate guard reason -----------------------------------------------------------------------


def test_guard_reason_names_personas_and_absent_without_regression(db):
    run(seed_versions("vb", "vc"))
    assert run(gate._guard_regressions(TARGET, "vb", "vc")) == []  # no round at all
    camp = add_round(db, "vb", 1, n=3)
    assert run(gate._guard_regressions(TARGET, "vb", "vc")) == []  # round but no regression for candidate
    scripts = {s["persona_id"]: s["id"] for s in run(repo_rounds.list_round_scripts(camp))}
    run(
        repo_rounds.save_regression(
            {"script_id": scripts["P00"], "version_id": "vc", "kind": "guard_check", "outcome": "passed"}
        )
    )
    assert run(gate._guard_regressions(TARGET, "vb", "vc")) == []  # nothing broken
    run(
        repo_rounds.save_regression(
            {"script_id": scripts["P01"], "version_id": "vc", "kind": "guard_check", "outcome": "failed"}
        )
    )
    run(
        repo_rounds.save_regression(
            {"script_id": scripts["P02"], "version_id": "vc", "kind": "fix_check", "outcome": "failed"}
        )
    )
    out = run(gate._guard_regressions(TARGET, "vb", "vc"))
    assert len(out) == 1 and "P01" in out[0] and "P00" not in out[0] and "P02" not in out[0]


def test_decide_gate_adds_guard_reason(db, monkeypatch):
    """decide_gate with a stubbed regression summary yields a failing GUARD_REGRESSED reason."""
    run(seed_versions("vb", "vc"))
    from agentbase.arena.contracts import CampaignBudget, ComparisonResult, EvalRun
    from agentbase.arena.db import repo_eval
    from agentbase.arena.eval import clustering, saved_cases

    async def ok(*a, **k):
        return True

    async def none(*a, **k):
        return []

    async def sel(run_):
        return 0

    monkeypatch.setattr(calibration, "is_calibrated", ok)
    monkeypatch.setattr(clustering, "cluster_eval_failures", none)
    monkeypatch.setattr(saved_cases, "outcomes", none)
    monkeypatch.setattr(saved_cases, "run_saved_cases", none)
    monkeypatch.setattr(saved_cases, "selected_count", sel)
    cmpr = lambda mt: ComparisonResult(  # noqa: E731
        metric=mt, baseline=0.7, candidate=0.7, delta=0.0, ci_low=-0.05, ci_high=0.05, p_value=0.5, n_pairs=60,
        verdict="equivalent",
    )  # fmt: skip
    ev = EvalRun(
        id=uuid.uuid4(), candidate_version="vc", baseline_version="vb", suite_id="s", seed=1, judge_config_hash="jh",
        status="completed", n_items_planned=60, n_items_done=60, looks=1,
        budget=CampaignBudget(max_conversations=1, max_llm_calls=1, max_tokens=1, max_wall_seconds=1, max_conversations_per_target=1),
        overall=[cmpr("pass_rate"), cmpr("quality_mean")],
    )  # fmt: skip
    run(repo_eval.save_eval_run(ev, {"run_salt": "x"}))
    clean = run(gate.decide_gate("vc", "vb", ev.id))
    assert "GUARD_REGRESSED" not in [r.code for r in clean.reasons] and clean.status == "pass"

    camp = uuid.uuid4()

    async def latest(target, version=None):
        return camp

    async def summ(c, v):
        return {"newly_broken": 1, "total": 1}

    async def scripts(c):
        return [{"id": "s1", "persona_id": "P07"}]

    async def regs(c, v):
        return [{"script_id": "s1", "kind": "guard_check", "outcome": "failed"}]

    monkeypatch.setattr(repo_rounds, "latest_round_campaign", latest)
    monkeypatch.setattr(repo_rounds, "regression_summary", summ)
    monkeypatch.setattr(repo_rounds, "list_round_scripts", scripts)
    monkeypatch.setattr(repo_rounds, "list_regressions", regs)
    res = run(gate.decide_gate("vc", "vb", ev.id))
    guard = [r for r in res.reasons if r.code == "GUARD_REGRESSED"]
    assert res.status == "fail" and not res.passed and len(guard) == 1 and "P07" in guard[0].detail
