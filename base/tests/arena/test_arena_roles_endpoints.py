# ruff: noqa: E501
"""Roles, judge, coach and prompt-registry endpoints (BE-K): shapes, sync status, prompt text/versions, coach blindness.

Rows are real (Postgres in a rolled-back transaction)."""

import asyncio
import threading
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import inspect
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from agentbase.arena import prompt_registry as pr
from agentbase.arena.api import routes_prompts, routes_roles
from agentbase.arena.db import models as m
from agentbase.arena.db import repo
from agentbase.db.session import engine


@pytest.fixture(autouse=True)
def db(monkeypatch):
    try:
        names = set(inspect(engine).get_table_names())
    except OperationalError:
        pytest.skip("database not reachable")
    if "arena_runs" not in names or "arena_tactics" not in names:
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
    yield conn
    outer.rollback()
    conn.close()


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(routes_roles.router)
    app.include_router(routes_prompts.router)
    pr.set_backend(pr.MemoryBackend())
    yield TestClient(app)
    pr.set_backend(None)


def test_roles_one_entry_per_role(client):
    body = client.get("/roles").json()
    assert [r["role"] for r in body["roles"]] == ["agent", "attacker", "simulator", "judge", "coach", "patcher"]
    by = {r["role"]: r for r in body["roles"]}
    for r in body["roles"]:
        assert r["provider"] and r["model"] and r["description"]
        assert {"calls", "tokens_in", "tokens_out", "usd"} <= set(r["usage"])
    assert {p["name"] for p in by["judge"]["prompts"]} >= {
        "arena.judge.system",
        "arena.judge.retry",
        "arena.judge.triage",
    }
    assert {p["name"] for p in by["coach"]["prompts"]} >= {
        "arena.coach.system",
        "arena.coach.user",
        "arena.coach.retry",
    }
    assert by["attacker"]["config"]["tactic_library_size"] > 0
    assert by["judge"]["config"]["config_hash"].startswith("sha256:")


def test_judge_describes_the_jury(client):
    j = client.get("/judge").json()
    assert j["k"]["allowed"] == {"min": 1, "max": 3} and j["k"]["default_eval"] >= 1
    assert "same transcript" in j["vote"]["what"] and any("more than half" in c for c in j["vote"]["combine"])
    assert j["config"]["hash"].startswith("sha256:")
    assert j["calibration"]["min_kappa"] == 0.7 and "by_split" in j["calibration"]["labels"]
    assert {p["name"] for p in j["prompts"]} >= {"arena.judge.system"}


def test_coach_empty_and_with_data(client, db):
    base = client.get("/coach").json()
    assert (
        base["blind_to_judge_text"] is True and "judge verdicts, findings or rationales" in base["inputs"]["never_sees"]
    )
    assert base["tactics"]["retired"] == [] and base["tactics"]["library_size"] > 0

    cid = uuid4()
    with Session(bind=db, join_transaction_mode="create_savepoint") as s:
        s.add(m.ArenaCampaign(id=cid, status="completed", seed=1, spec={}, budget={}, generation=1))
        s.flush()
        s.add(
            m.ArenaTactic(id="T-test-99", name="New", family="test", description="d", origin="coach", campaign_id=cid)
        )
        s.add(
            m.ArenaAttackPlan(
                id=uuid4(),
                campaign_id=cid, target_id="own", persona_id="P01", tactic_ids=["T-test-99"], account_id="a",
                variables={}, language="en", max_turns=4, seed=7, generation=1, opener_hint="hello",
                coach_notes="try pressure", state="done",
            )
        )  # fmt: skip
        s.commit()
    got = client.get("/coach").json()
    rnd = next(r for r in got["rounds"] if r["campaign_id"] == str(cid))
    assert rnd["generation"] == 1 and rnd["source"] == "coach" and rnd["openers_written"] == 1
    assert [t["id"] for t in rnd["tactics_added"]] == ["T-test-99"]
    assert rnd["plans"][0]["rationale"] == "try pressure"
    assert "T-test-99" in got["tactics"]["coach_added"]


def test_run_coach_404(client):
    assert client.get(f"/runs/{uuid4()}/coach").status_code == 404


def test_prompt_text_versions_and_sync_status(client):
    st = client.get("/prompts/sync-status").json()
    assert st["mlflow_reachable"] is True and st["local_prompts"] > 0 and st["last_sync"] is None
    rep = client.post("/prompts/sync").json()
    assert rep["errors"] == [] and any(r["name"] == "arena.judge.system" for r in rep["registered"])
    again = client.post("/prompts/sync").json()
    assert again["registered"] == [] and "arena.judge.system" in again["unchanged"]
    st = client.get("/prompts/sync-status").json()
    assert st["last_ok_at"] and st["last_error"] is None and st["in_sync"] is True
    p = client.get("/prompts/arena.judge.system").json()
    assert p["text"] and p["in_registry"] and p["registry_up_to_date"] and p["versions"][0]["text"] == p["text"]
    assert {"arena.live_smoke.json_probe", "arena.coach.retry", "arena.judge.triage"} <= {
        r["name"] for r in client.get("/prompts").json()
    }
    assert client.get("/prompts/arena.nope").status_code == 404


def test_sync_status_when_mlflow_down(client):
    class Down(pr.MemoryBackend):
        def ping(self):
            raise ConnectionError("down")

    pr.set_backend(Down())
    st = client.get("/prompts/sync-status").json()
    assert st["mlflow_reachable"] is False and "down" in st["mlflow_error"]
