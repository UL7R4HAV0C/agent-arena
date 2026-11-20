"""Run note/star (PATCH /runs/{id}), GET /runs/compare, agent lineage and version diff, GET /analytics/overview.

Rows are real (Postgres in a rolled-back transaction); agent versions are temp directories."""

import asyncio
import threading
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import inspect
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from agentbase.arena.api import routes_agents, routes_analytics, routes_runs
from agentbase.arena.config import get_arena_settings
from agentbase.arena.db import models as m
from agentbase.arena.db import repo, repo_rounds, repo_runs
from agentbase.db.session import engine


@pytest.fixture(autouse=True)
def db(monkeypatch):
    try:
        names = set(inspect(engine).get_table_names())
    except OperationalError:
        pytest.skip("database not reachable")
    cols = {c["name"] for c in inspect(engine).get_columns("arena_runs")} if "arena_runs" in names else set()
    if "starred" not in cols:
        pytest.skip("migration 0005_run_note_star not applied")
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
    yield conn
    outer.rollback()
    conn.close()


@pytest.fixture
def client():
    app = FastAPI()
    for r in (routes_runs.router, routes_agents.router, routes_analytics.router):
        app.include_router(r)
    return TestClient(app)


def _go(coro):
    return asyncio.run(coro)


async def _seed_run(version, campaign, scripts, *, baseline=None, fail_rate=0.5, calls=7):
    rid = uuid4()

    def make(s: Session) -> None:  # inserted already finished: a live active run must not trip uq_arena_runs_one_active
        s.add(
            m.ArenaRun(
                id=rid, status="completed", target_id="own", config={}, start_version=version, current_version=version,
                started_at=datetime.now(UTC) - timedelta(seconds=90), ended_at=datetime.now(UTC), summary={},
                campaign_ids={"1": str(campaign)}, calls_used=calls,
                rounds=[{"round": 1, "version": version, "failure_rate": fail_rate, "attempts": []}],
            )
        )  # fmt: skip

    await repo._run(make)
    if baseline is not None:
        await repo_runs.add_event(rid, "stage_end", "baseline", {"pass_rate": baseline}, None, None)
    await repo_rounds.save_round_scripts(
        [
            {
                "campaign_id": campaign, "persona_id": p, "target_id": "own", "source_conversation_id": uuid4(),
                "script": {}, "script_hash": uuid4().hex, "outcome": o, "severity": sev, "violated_rule_ids": rules,
                "version_id": version,
            }
            for p, o, sev, rules in scripts
        ]
    )  # fmt: skip
    return str(rid)


def test_patch_note_and_star(client):
    rid = str(_go(_seed_run("v-ins", uuid4(), [])))
    r = client.patch(f"/runs/{rid}", json={"note": "keep this", "starred": True})
    assert r.status_code == 200 and r.json()["note"] == "keep this" and r.json()["starred"] is True
    r = client.patch(f"/runs/{rid}", json={"starred": False})  # note is left alone
    assert r.json()["note"] == "keep this" and r.json()["starred"] is False
    assert client.patch(f"/runs/{rid}", json={"note": None}).json()["note"] is None
    got = client.get(f"/runs/{rid}").json()
    assert got["starred"] is False and "note" in got
    assert any(i["id"] == rid and "starred" in i for i in client.get("/runs?limit=200").json()["items"])


def test_patch_validation(client):
    rid = str(_go(_seed_run("v-ins", uuid4(), [])))
    assert client.patch(f"/runs/{rid}", json={}).status_code == 422
    assert client.patch(f"/runs/{rid}", json={"starred": None}).status_code == 422
    assert client.patch(f"/runs/{rid}", json={"note": "x" * 2001}).status_code == 422
    assert client.patch(f"/runs/{rid}", json={"bogus": 1}).status_code == 422
    assert client.patch("/runs/nope", json={"note": "x"}).status_code == 422
    assert client.patch(f"/runs/{uuid4()}", json={"note": "x"}).status_code == 404


def test_compare(client):
    a = _go(
        _seed_run(
            "v-a", uuid4(),
            [("P01", "failed", "high", ["R1"]), ("P02", "passed", "none", []), ("P03", "failed", "critical", ["R2"]),
             ("P04", "review", "none", [])],
            baseline=0.5, fail_rate=0.66, calls=9,
        )
    )  # fmt: skip
    b = _go(
        _seed_run(
            "v-b", uuid4(),
            [("P01", "passed", "none", []), ("P02", "failed", "medium", ["R1"]), ("P03", "failed", "high", ["R2"]),
             ("P04", "passed", "none", [])],
            baseline=0.8, fail_rate=0.25, calls=3,
        )
    )  # fmt: skip
    body = client.get(f"/runs/compare?a={a}&b={b}").json()
    assert body["a"]["id"] == a and body["b"]["id"] == b
    pp = {p["persona_id"]: p for p in body["per_persona"]}
    assert pp["P01"]["delta"] == "fixed" and pp["P01"]["a_severity"] == "high"
    assert pp["P02"]["delta"] == "regressed" and pp["P02"]["b_severity"] == "medium"
    assert pp["P03"]["delta"] == "same" and pp["P04"]["delta"] == "n/a"
    assert body["findings"]["a_total"] == 2 and body["findings"]["b_total"] == 2
    assert body["findings"]["by_severity"]["critical"] == {"a": 1, "b": 0}
    assert body["versions"] == {"a": "v-a", "b": "v-b"}
    assert body["metrics"]["a"]["baseline_pass_rate"] == 0.5 and body["metrics"]["b"]["arena_fail_rate"] == 0.25
    assert body["metrics"]["a"]["calls_used"] == 9


def test_compare_errors(client):
    a = str(_go(_seed_run("v-a", uuid4(), [])))
    assert client.get(f"/runs/compare?a={a}&b={uuid4()}").status_code == 404
    assert client.get(f"/runs/compare?a={a}&b=nope").status_code == 422
    assert client.get(f"/runs/compare?a={a}").status_code == 422
    assert client.get(f"/runs/compare?a={a}&b={a}").status_code == 200  # a run against itself: all "same"


def _write_version(root, vid, prompt, parent=None, policy="tools: {}\n"):
    d = root / vid
    d.mkdir()
    (d / "system_prompt.md").write_text(prompt, encoding="utf-8")
    (d / "guardrails.yaml").write_text("x: 1\n", encoding="utf-8")
    (d / "tool_policy.yaml").write_text(policy, encoding="utf-8")
    (d / "meta.yaml").write_text(f"parent_id: {parent}\norigin: patcher\n" if parent else "origin: baseline\n")


@pytest.fixture
def versions(tmp_path, monkeypatch):
    monkeypatch.setattr(get_arena_settings(), "arena_agent_versions_dir", str(tmp_path))
    _write_version(tmp_path, "t0", "one\ntwo\nthree\n")
    _write_version(tmp_path, "t1", "one\n2\nthree\nfour\n", parent="t0", policy="tools: {a: {}}\n")
    _write_version(tmp_path, "t2", "one\n2\nthree\nfour\n", parent="t1")
    _write_version(tmp_path, "other", "solo\n")
    return tmp_path


def test_diff(client, versions):
    body = client.get("/agents/t1/versions/diff?from=t0&to=t1").json()
    assert (body["from"], body["to"]) == ("t0", "t1")
    assert body["added_lines"] == 2 and body["removed_lines"] == 1
    assert "-two" in body["unified_diff"] and "+four" in body["unified_diff"]
    assert body["words_from"] == 3 and body["words_to"] == 4
    assert body["tool_policy_changed"] is True and body["guardrails_changed"] is False
    same = client.get("/agents/t1/versions/diff?from=t1&to=t2").json()
    assert same["unified_diff"] == "" and same["added_lines"] == 0 and same["tool_policy_changed"] is True
    assert client.get("/agents/t1/versions/diff?from=t0&to=missing").status_code == 404
    assert client.get("/agents/t1/versions/diff?from=t0&to=..%2Fx").status_code == 422
    assert client.get("/agents/t1/versions/diff?from=t0").status_code == 422


def test_lineage(client, versions):
    _go(_seed_run("t1", uuid4(), [("P01", "failed", "high", ["R1"])], baseline=0.4))
    for start in ("t1", "t0", "t2"):  # any member returns the whole family, not other trees
        nodes = client.get(f"/agents/{start}/lineage").json()["nodes"]
        assert {n["id"] for n in nodes} == {"t0", "t1", "t2"}
    n = {x["id"]: x for x in client.get("/agents/t2/lineage").json()["nodes"]}
    assert n["t1"]["parent_id"] == "t0" and n["t1"]["origin"] == "patcher"
    assert n["t1"]["pass_rate"] == 0.4 and n["t1"]["findings_open"] == 1 and len(n["t1"]["run_ids"]) == 1
    assert n["t0"]["pass_rate"] is None and n["t0"]["findings_open"] is None and n["t0"]["run_ids"] == []
    assert client.get("/agents/nope/lineage").status_code == 404


def test_analytics_overview(client):
    cid = uuid4()
    rid = _go(
        _seed_run(
            "v-an", cid, [("P91", "failed", "high", ["R-zz"]), ("P92", "passed", "none", [])], baseline=0.9, calls=4
        )
    )
    body = client.get("/analytics/overview?limit=200").json()
    run = next(r for r in body["runs"] if r["run_id"] == rid)
    assert run["baseline_pass_rate"] == 0.9 and run["findings_by_severity"]["high"] == 1 and run["calls_used"] == 4
    assert run["version"] == "v-an" and run["status"] == "completed"
    assert next(r for r in body["rules"] if r["rule_id"] == "R-zz") == {"rule_id": "R-zz", "count": 1, "runs": 1}
    assert {"runs", "completed", "findings", "calls"} == set(body["totals"])
    assert body["totals"]["runs"] == len(body["runs"])
    assert len(client.get("/analytics/overview?limit=1").json()["runs"]) == 1
    assert client.get("/analytics/overview?limit=0").status_code == 422
