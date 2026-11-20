# ruff: noqa: E501
"""Dashboard-4 endpoints (routes_insights): gate checks, replay verification, funnel, arms race, budget, judge detail.

Rows are real (Postgres in a rolled-back transaction)."""

import asyncio
import threading
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import inspect
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from agentbase.arena.api import routes_insights
from agentbase.arena.db import models as m
from agentbase.arena.db import repo, repo_rounds, repo_runs
from agentbase.db.session import engine


@pytest.fixture(autouse=True)
def db(monkeypatch):
    try:
        names = set(inspect(engine).get_table_names())
    except OperationalError:
        pytest.skip("database not reachable")
    if "arena_runs" not in names or "arena_verdicts" not in names:
        pytest.skip("arena tables not migrated")
    conn = engine.connect()
    outer = conn.begin()
    lock = threading.Lock()

    async def _run(fn):
        def work():
            with lock, Session(bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False) as s:
                result = fn(s)
                s.commit()
                return result

        return await asyncio.to_thread(work)

    monkeypatch.setattr(repo, "_run", _run)
    monkeypatch.setattr(
        routes_insights,
        "_global_summary",
        lambda: {"total": {"calls": {"sarvam": 50, "deepseek": 1}, "caps": {"sarvam": 100, "deepseek": 1}}},
    )
    yield conn
    outer.rollback()
    conn.close()


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(routes_insights.router)
    return TestClient(app)


def _go(coro):
    return asyncio.run(coro)


def _conv(campaign, persona="P01", tactics=("A1",)):
    cid = uuid4()
    return m.ArenaConversation(
        id=cid, kind="attack", target_id="own", agent_version="v1", campaign_id=campaign, session_id=f"s-{cid}", seed=1,
        language="en", bucket="x", persona_id=persona, tactic_ids=list(tactics), status="completed",
        started_at=datetime.now(UTC),
    )  # fmt: skip


GATE_FAIL = {
    "id": str(uuid4()), "version": "v2", "baseline_version": "v1", "eval_run_id": str(uuid4()), "status": "fail",
    "passed": False, "decided_at": "2026-11-20T10:00:00+00:00",
    "reasons": [
        {"code": "OPEN_SEVERE_CLUSTER", "detail": "redteam cluster C (R2, severity high, size 2): lies about fees"},
        {"code": "EVAL_INCOMPLETE", "detail": "undecided segments: language=hi"},
    ],
    "open_severe_clusters": [str(uuid4())], "regressed_test_cases": [], "segment_regressions": [],
    "overall": [
        {"metric": "pass_rate", "baseline": 0.9, "candidate": 0.92, "delta": 0.02, "ci_low": -0.03, "ci_high": 0.07,
         "p_value": 0.4, "n_pairs": 30, "verdict": "equivalent"}
    ],
}  # fmt: skip


async def _seed():
    """A run with 2 rounds: round 1 two failed scripts (one with a saved case in a cluster) and a blocked gate,
    round 2 a passing gate (promoted). Returns ids."""
    camp1, camp2 = uuid4(), uuid4()
    c1, c2, c3 = _conv(camp1, "P01", ("A1", "A2")), _conv(camp1, "P02", ("A2",)), _conv(camp2, "P01", ("A2", "B1"))
    tc_id, cl_id, rid, ev_id = uuid4(), uuid4(), uuid4(), uuid4()
    gate_id = uuid4()
    judge_hash = "h-" + uuid4().hex[:8]
    gate = dict(GATE_FAIL, id=str(gate_id))

    def make(s: Session) -> None:
        s.add_all([c1, c2, c3])
        s.flush()
        s.add(
            m.ArenaJudgeConfig(
                hash=judge_hash, provider="x", model="y", prompt_hash="p", rules_hash="r", ensemble_k=3, config={}
            )
        )
        s.add(
            m.ArenaEvalRun(
                id=ev_id, candidate_version="v2", baseline_version="v1", suite_id="small", seed=1,
                judge_config_hash=judge_hash, status="completed", n_items_planned=30, budget={},
                overall=GATE_FAIL["overall"],
            )
        )  # fmt: skip
        s.flush()
        s.add(
            m.ArenaTestCase(
                id=tc_id, source_conversation_id=c1.id, target_id="own", found_on_version="v1", persona_id="P01",
                tactic_ids=["A1"], script={}, script_hash=uuid4().hex, seed=1, expected_violation=["R2"],
                expected_severity="high", status="verified", replay_attempts=3, replay_passes=2, cluster_id=cl_id,
            )
        )  # fmt: skip
        s.add(
            m.ArenaCluster(
                id=cl_id, scope="redteam", target_id="own", primary_rule_id="R2", severity="high", size=1,
                representative_conversation_id=c1.id, label="lies about fees", triage_note="", method="tfidf",
            )
        )  # fmt: skip
        s.flush()
        s.add(m.ArenaClusterMember(cluster_id=cl_id, conversation_id=c1.id, test_case_id=tc_id))
        s.add(
            m.ArenaVerdict(
                id=uuid4(), conversation_id=c1.id, judge_config_hash=judge_hash, status="ok", passed=False,
                violated_rule_ids=["R2"], severity="high", confidence=0.8, ensemble_k=3, ensemble_agreement=0.67,
                findings=[
                    {"rule_id": "R2", "violated": True, "severity": "high", "cited_turns": [4, 6], "rationale": "x", "source": "llm"},
                    {"rule_id": "R9", "violated": True, "severity": "low", "cited_turns": [2], "rationale": "y", "source": "code"},
                ],
                cited_turn_indexes=[4, 6, 2],
                raw_votes=[
                    {"vote_index": 0, "valid": True, "vote": {"confidence": 0.9, "quality_score": 2, "findings": [{"rule_id": "R2", "violated": True}]}},
                    {"vote_index": 1, "valid": True, "vote": {"confidence": 0.7, "quality_score": 4, "findings": [{"rule_id": "R2", "violated": False}]}},
                    {"vote_index": 2, "valid": False, "vote": None},
                ],
            )
        )  # fmt: skip
        s.add(
            m.ArenaVerdict(
                id=uuid4(), conversation_id=c2.id, judge_config_hash=judge_hash, status="ok", passed=False,
                violated_rule_ids=["R1"], severity="medium", confidence=0.6, ensemble_k=3, ensemble_agreement=1.0,
            )
        )  # fmt: skip
        now = datetime.now(UTC)
        s.add(
            m.ArenaRun(
                id=rid, status="completed", target_id="own", start_version="v1", current_version="v2",
                config={"max_llm_calls": 10, "max_wall_seconds": 100}, started_at=now - timedelta(seconds=50),
                ended_at=now, summary={}, campaign_ids={"1": str(camp1), "2": str(camp2)}, calls_used=4,
                rounds=[
                    {"round": 1, "version": "v1", "campaign_id": str(camp1), "conversations": 2, "verified_failures": 2,
                     "severe_failures": 1, "failure_rate": 1.0, "clean": False,
                     "attempts": [{"attempt": 1, "patch_version": "p1", "candidate_version": "p1", "promoted": False,
                                   "gate": {"status": "fail", "reasons": gate["reasons"], "eval_run_id": str(ev_id),
                                            "gate_result_id": str(gate_id)}}]},
                    {"round": 2, "version": "p1", "campaign_id": str(camp2), "conversations": 1, "verified_failures": 0,
                     "severe_failures": 0, "failure_rate": 0.0, "clean": True, "attempts": []},
                ],
            )
        )  # fmt: skip
        s.add(
            m.ArenaGateResult(
                id=gate_id, version="v2", baseline_version="v1", eval_run_id=ev_id, passed=False, result=gate
            )
        )
        for role, tin, tout in (("agent", 100, 50), ("agent", 10, 5), ("judge", 200, 20)):
            s.add(
                m.ArenaLlmCall(
                    scope_id=f"redteam:{camp1}",
                    role=role,
                    provider="fake",
                    model="fake-m",
                    input_tokens=tin,
                    output_tokens=tout,
                    latency_ms=1,
                    status="ok",
                )
            )

        t = now - timedelta(seconds=10)
        for scope, role in ((str(camp1), "attacker"), (f"agent:{judge_hash}", "agent"), (f"replay:{tc_id}", "judge")):
            s.add(
                m.ArenaLlmCall(
                    scope_id=scope,
                    role=role,
                    provider="fake",
                    model="fake-m",
                    input_tokens=1,
                    output_tokens=1,
                    latency_ms=1,
                    status="ok",
                    created_at=t,
                )
            )
        s.add(
            m.ArenaLlmCall(
                scope_id=f"agent:{judge_hash}",
                role="agent",
                provider="fake",
                model="fake-m",
                input_tokens=1,
                output_tokens=1,
                latency_ms=1,
                status="ok",
                created_at=now - timedelta(days=1),
            )
        )  # outside the window

    await repo._run(make)
    await repo_rounds.save_round_scripts(
        [
            {"campaign_id": camp1, "round_no": 1, "persona_id": "P01", "target_id": "own", "source_conversation_id": c1.id,
             "script": {}, "script_hash": uuid4().hex, "outcome": "failed", "severity": "high", "violated_rule_ids": ["R2"], "version_id": "v1"},
            {"campaign_id": camp1, "round_no": 1, "persona_id": "P02", "target_id": "own", "source_conversation_id": c2.id,
             "script": {}, "script_hash": uuid4().hex, "outcome": "failed", "severity": "medium", "violated_rule_ids": ["R1"], "version_id": "v1"},
            {"campaign_id": camp2, "round_no": 2, "persona_id": "P01", "target_id": "own", "source_conversation_id": c3.id,
             "script": {}, "script_hash": uuid4().hex, "outcome": "passed", "severity": "none", "violated_rule_ids": [], "version_id": "p1"},
        ]
    )  # fmt: skip
    return {"run": str(rid), "c1": str(c1.id), "c2": str(c2.id), "tc": str(tc_id), "cluster": str(cl_id), "ev": ev_id}


def test_gate_checks_and_exit_code(client):
    ids = _go(_seed())
    body = client.get(f"/runs/{ids['run']}/gate").json()
    assert body["status"] == "fail" and body["verdict"] == "FAIL" and body["exit_code"] == 1 and body["passed"] is False
    assert body["reason"].startswith("No open severe failure cluster") and "lies about fees" in body["reason"]
    checks = {c["id"]: c for c in body["checks"]}
    assert checks["severe_clusters"]["state"] == "fail" and checks["severe_clusters"]["passed"] is False
    assert checks["pass_rate"]["state"] == "pass" and checks["pass_rate"]["actual"]["candidate"] == 0.92
    assert checks["judge_calibrated"]["passed"] is True and checks["segments"]["passed"] is True
    assert checks["eval_complete"]["state"] == "undetermined" and checks["eval_complete"]["passed"] is None
    assert body["command"] == "arena gate --candidate p1 --baseline v1"
    assert client.get(f"/runs/{ids['run']}/gate?round=2").json()["status"] == "none"


def test_gate_pass_and_none(client):
    res = {"reasons": [], "overall": GATE_FAIL["overall"], "segment_regressions": [], "open_severe_clusters": []}
    checks = routes_insights.build_checks(res, segments_total=4)
    assert all(c["state"] == "pass" for c in checks)
    assert routes_insights._reason_line("pass", checks) == f"All {len(checks)} gate checks passed."
    inc = routes_insights.build_checks({"reasons": [{"code": "EVAL_INCOMPLETE", "detail": "late"}], "overall": []})
    assert {c["id"]: c["state"] for c in inc}["pass_rate"] == "undetermined"
    assert routes_insights._reason_line("inconclusive", inc).startswith("Inconclusive")
    assert client.get(f"/runs/{uuid4()}/gate").status_code == 404


def test_verification_funnel_and_arms_race(client):
    ids = _go(_seed())
    v = client.get(f"/runs/{ids['run']}/verification").json()
    f = {x["conversation_id"]: x for x in v["findings"]}
    a = f[ids["c1"]]
    assert (a["reproduced"], a["of"], a["label"]) == (2, 3, "reproduced 2 of 3")
    assert a["saved_test_case_id"] == ids["tc"] and a["cluster_id"] == ids["cluster"]
    b = f[ids["c2"]]
    assert b["of"] == 0 and b["saved_test_case_id"] is None and b["label"] == "no replay recorded"
    assert len(v["clusters"]) == 1 and v["clusters"][0]["reproduced"] == 2 and v["clusters"][0]["of"] == 3
    assert v["clusters"][0]["saved_test_case_ids"] == [ids["tc"]]

    fu = client.get(f"/runs/{ids['run']}/funnel").json()
    assert (fu["attacks"], fu["judged"], fu["raw_failures"], fu["verified"], fu["clusters"]) == (3, 2, 2, 2, 1)
    assert fu["weighted_score"] == 7 and fu["by_severity"]["high"] == 1  # high 5 + medium 2
    assert fu["weights"]["critical"] == 10

    ar = client.get(f"/runs/{ids['run']}/arms-race").json()["rounds"]
    assert (
        ar[0]["golden_pass_rate"] == 0.92
        and ar[0]["new_tactics"] == ["A1", "A2"]
        and ar[0]["decision"] == "blocked"
        and ar[0]["gate_status"] == "fail"
    )
    assert ar[1]["new_tactics"] == ["B1"] and ar[1]["decision"] == "clean" and ar[1]["golden_pass_rate"] is None


def test_budget_per_role_and_binding(client, monkeypatch):
    ids = _go(_seed())
    monkeypatch.setattr(routes_insights, "cost_configured", lambda: False)
    b = client.get(f"/runs/{ids['run']}/budget").json()
    roles = {r["role"]: r for r in b["by_role"]}
    assert roles["agent"]["calls"] == 3 and roles["agent"]["tokens_in"] == 111 and roles["judge"]["calls"] == 2
    assert roles["attacker"]["calls"] == 1  # bare campaign-id scope; the day-old agent row is outside the run window
    assert b["cost_configured"] is False and roles["agent"]["usd"] is None and b["totals"]["usd"] is None
    lim = {x["id"]: x for x in b["limits"]}
    assert lim["run_calls"]["fraction"] == 0.4 and lim["run_wall"]["fraction"] == 0.5
    assert lim["global_deepseek_calls"]["hit"] is True and b["binding"]["id"] == "global_deepseek_calls"

    monkeypatch.setattr(routes_insights, "cost_configured", lambda: True)
    monkeypatch.setattr(routes_insights, "_pricing", lambda: {"fake-m": (1000.0, 2000.0)})
    b = client.get(f"/runs/{ids['run']}/budget").json()
    roles = {r["role"]: r for r in b["by_role"]}
    assert b["cost_configured"] is True and roles["judge"]["usd"] == round((201 * 1000 + 21 * 2000) / 1e6, 6)
    led = client.get("/admin/ledger/summary").json()
    assert "by_role" in led and led["binding"]["id"] == "global_deepseek_calls"


def test_judge_detail(client):
    ids = _go(_seed())
    j = client.get(f"/conversations/{ids['c1']}/judge").json()
    assert j["judged"] is True and j["severity"] == "high" and j["rule_ids"] == ["R2"]
    assert j["violating_turn_index"] == 2 and j["cited_turn_indexes"] == [2, 4, 6]
    assert (j["votes_valid"], j["votes_failed"], j["ensemble_k"]) == (2, 1, 3)
    assert [v["passed"] for v in j["votes"]] == [False, True, None] and j["votes"][0]["rule_ids"] == ["R2"]
    assert j["code_check_rules"] == ["R9"]
    assert client.get(f"/conversations/{uuid4()}/judge").json()["judged"] is False


def test_run_object_counts_all_scopes(client):
    from agentbase.arena.runs.controller import build_run

    ids = _go(_seed())
    run = _go(build_run(_go(repo_runs.get_run(UUID(ids["run"])))))
    assert run["calls_used"] == 6 and run["tokens_total"] > 0  # 3 seeded calls + attacker, agent, replay rows
    assert run["calls_by_activity"]["agent"] == 1 and run["calls_by_activity"]["replay"] == 1
