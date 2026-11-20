"""Orchestrated runs: the state machine end to end against a scripted stub of the arena (no LLM, no network).

Rows are real (arena_runs / arena_run_events / arena_run_decisions in a rolled-back transaction); every arena call the
controller makes (`runs/ops.py`) is replaced by `StubOps`. Requests go through the real routes via an in-memory ASGI
client, the way the frontend calls them.
"""

import asyncio
import json
import shutil
import threading
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import inspect
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from agentbase.arena.api import routes_runs
from agentbase.arena.contracts import AgentVersion, TargetSpec
from agentbase.arena.db import repo, repo_runs
from agentbase.arena.errors import BudgetExceeded
from agentbase.arena.eval.suite import load_suite
from agentbase.arena.runs import controller, events
from agentbase.arena.runs import ops as live_ops
from agentbase.arena.runs.ops import EditInvalid, EvalOutcome, PatchRejected, PatchResult
from agentbase.db.session import engine as db_engine

PERSONAS = ["P01", "P02"]


@pytest.fixture
def db(monkeypatch):
    try:
        names = set(inspect(db_engine).get_table_names())
    except OperationalError:
        pytest.skip("database not reachable")
    if "arena_runs" not in names:
        pytest.skip("migration 0003_runs not applied")
    conn = db_engine.connect()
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
    monkeypatch.setattr(controller, "POLL_S", 0.01)
    monkeypatch.setattr(controller, "TICK_S", 0.02)
    monkeypatch.setattr(routes_runs, "STREAM_TICK_S", 0.02)
    yield conn
    controller.manager.reset()
    outer.rollback()
    conn.close()


async def seed(*versions, target="own"):
    await repo.upsert_target(
        TargetSpec(id=target, name=target, owner="us", base_url="http://x:9", controllable_env=False, enabled=True)
    )
    for v in versions:
        await repo.upsert_version(
            AgentVersion(
                id=v,
                target_id=target,
                endpoint_url=f"http://agents/{v}",
                origin="baseline",
                status="promoted",
                created_at=datetime.now(UTC),
            )  # fmt: skip
        )


class StubOps:
    """Scripted arena. `severe[i]` says whether round i+1 holds a verified severe failure; `gates` is the gate status
    per patch attempt; `hold_arena` keeps the campaign running until `release()`."""

    def __init__(self, severe=(True,), gates=("pass",), baseline_pass=0.9, hold_arena=False, patch_rejects=0):
        self.severe, self.gates, self.baseline_pass = list(severe), list(gates), baseline_pass
        self.patch_rejects = patch_rejects
        self.killed = False
        self.calls: list[tuple] = []
        self.campaigns: dict[str, dict] = {}
        self.armsrace: list[dict] = []
        self.patches = 0
        self.gate_i = 0
        self.arena_open = asyncio.Event()
        if not hold_arena:
            self.arena_open.set()
        self.raise_in_patch: Exception | None = None

    def release(self):
        self.arena_open.set()

    async def is_killed(self):
        return self.killed

    async def run_eval(self, candidate, baseline, suite_id, k, *, cluster, on_progress):
        self.calls.append(("eval", candidate, baseline, suite_id, cluster))
        if on_progress:
            await on_progress({"done": 30, "total": 30, "passed": 27, "status": "running"})
        rate = self.baseline_pass if baseline == candidate else None
        return EvalOutcome(eval_run_id=str(uuid4()), status="completed", pass_rate=rate, n_judged=30, n_passed=27)

    async def gate(self, candidate, baseline, eval_run_id):
        status = self.gates[min(self.gate_i, len(self.gates) - 1)]
        self.gate_i += 1
        self.calls.append(("gate", candidate, baseline, status))
        return {
            "id": str(uuid4()),
            "status": status,
            "reasons": [] if status == "pass" else [{"code": "X", "detail": "d"}],
        }

    async def promote(self, version, gate_result_id):
        self.calls.append(("promote", version))

    async def readiness(self, version):
        return {"ready": True, "checks": [{"name": "gate_passed", "ok": True, "detail": "ok"}]}

    async def start_campaign(self, spec):
        cid = str(uuid4())
        self.campaigns[cid] = {"spec": spec, "round": len(self.campaigns), "polls": 0, "stopped": False}
        self.calls.append(("campaign", spec["version_id"], spec["budget"]["max_llm_calls"]))
        return cid, len(spec["persona_ids"])

    async def campaign_status(self, cid):
        c = self.campaigns[cid]
        c["polls"] += 1
        if c["stopped"]:
            status = "stopped"
        elif not self.arena_open.is_set() or c["polls"] < 3:
            status = "running"
        else:
            status = "completed"
        n = len(c["spec"]["persona_ids"])
        sev = self._is_severe(c)
        return {
            "id": cid, "status": status, "budget": {"used_llm_calls": 10 * c["polls"]},
            "counts": {"conversations": n, "candidates": 0, "verified": 1 if sev else 0, "flaky": 0, "rejected": 0},
        }  # fmt: skip

    def _is_severe(self, c):
        return self.severe[min(c["round"], len(self.severe) - 1)]

    async def campaign_progress(self, cid):
        c = self.campaigns[cid]
        done = c["polls"] >= 3 and self.arena_open.is_set()
        return [
            {"conversation_id": str(uuid4()), "persona_id": p, "status": "completed" if done else "running",
             "turns": 4 if done else 1, "judged": done}
            for p in c["spec"]["persona_ids"]
        ]  # fmt: skip

    async def stop_campaign(self, cid):
        self.campaigns[cid]["stopped"] = True
        self.calls.append(("stop_campaign", cid))

    async def freeze_round(self, cid):
        return len(self.campaigns[cid]["spec"]["persona_ids"])

    async def round_table(self, cid):
        c = self.campaigns[cid]
        sev = self._is_severe(c)
        return [
            {"persona_id": p, "conversation_id": str(uuid4()), "outcome": "failed" if sev and i == 0 else "passed",
             "severity": "high" if sev and i == 0 else "none", "violated_rule_ids": ["R3"] if sev and i == 0 else [],
             "verified": bool(sev and i == 0)}
            for i, p in enumerate(c["spec"]["persona_ids"])
        ]  # fmt: skip

    async def open_clusters(self, target_id, limit):
        return [{"id": str(uuid4()), "primary_rule_id": "R3", "severity": "high", "size": 2, "status": "open"}]

    async def propose_patch(self, parent, cluster_ids):
        if self.raise_in_patch is not None:
            raise self.raise_in_patch
        if self.patch_rejects > 0:
            self.patch_rejects -= 1
            raise PatchRejected("no valid proposal", ["bad rule id"])
        self.patches += 1
        v = f"{parent}-p{self.patches}"
        self.calls.append(("patch", parent, v))
        return PatchResult(
            version=v, change_log=[{"rule_id": "R3", "change": "refuse"}], words_before=100, words_after=120
        )

    async def create_edit_version(self, patch_version, system_prompt):
        if "BAD" in system_prompt:
            raise EditInvalid(["template variable dropped"])
        self.calls.append(("edit", patch_version))
        return f"{patch_version}-edit"

    async def discard_edit_version(self, version_id):
        self.calls.append(("discard_edit", version_id))

    async def regression(self, cid, version):
        self.calls.append(("regression", version))
        return {"table": [
            {"persona_id": "P01", "kind": "fix_check", "after": "passed"},
            {"persona_id": "P02", "kind": "guard_check", "after": "passed"},
        ]}  # fmt: skip

    async def evolve(self, cid, n):
        return {}

    async def append_armsrace(self, point):
        self.armsrace.append(point)


class Harness:
    def __init__(self, stub: StubOps, client: httpx.AsyncClient):
        self.stub, self.client = stub, client

    async def start(self, **body):
        body = {"start_version": "v0", "personas": PERSONAS, "rounds": 1, "attempts": 1, "skip_baseline": True, **body}
        r = await self.client.post("/runs", json=body)
        assert r.status_code == 201, r.text
        return r.json()["run_id"]

    async def run(self, rid):
        return (await self.client.get(f"/runs/{rid}")).json()

    async def events(self, rid, after=0):
        return (await self.client.get(f"/runs/{rid}/events", params={"after": after, "limit": 500})).json()

    async def kinds(self, rid):
        return [(e["kind"], e["stage"]) for e in (await self.events(rid))["events"]]

    async def wait(self, rid, statuses, timeout=15.0):
        end = asyncio.get_event_loop().time() + timeout
        while True:
            run = await self.run(rid)
            if run["status"] in statuses:
                return run
            assert asyncio.get_event_loop().time() < end, f"run stuck in {run['status']} / {run['stage']}"
            await asyncio.sleep(0.02)

    async def wait_event(self, rid, kind, stage=None, timeout=15.0):
        end = asyncio.get_event_loop().time() + timeout
        while True:
            for e in (await self.events(rid))["events"]:
                if e["kind"] == kind and (stage is None or e["stage"] == stage):
                    return e
            assert asyncio.get_event_loop().time() < end, f"no {kind}/{stage} event"
            await asyncio.sleep(0.02)

    async def decide(self, rid, did, **body):
        return await self.client.post(f"/runs/{rid}/decisions/{did}", json=body)


def scenario(stub_kwargs=None):
    """Decorator-free helper: run `body(h)` with a seeded DB, a stubbed arena and an ASGI client."""

    def deco(body):
        def test(db):
            async def go():
                await seed("v0")
                stub = StubOps(**(stub_kwargs or {}))
                controller.manager.reset()
                controller.manager.ops = stub
                app = FastAPI()
                app.include_router(routes_runs.router)
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
                    await body(Harness(stub, client))

            asyncio.run(go())

        test.__name__ = body.__name__
        test.__doc__ = body.__doc__
        return test

    return deco


# ---- full runs ------------------------------------------------------------------------------------


@scenario({"severe": [True], "gates": ["pass"]})
async def test_auto_accept_run_patches_gates_and_promotes(h):
    rid = await h.start(auto_accept=True)
    run = await h.wait(rid, {"completed", "failed"})
    assert run["status"] == "completed", run["error"]
    assert run["promoted_version"] == "v0-p1" and run["current_version"] == "v0-p1"
    r1 = run["rounds"][0]
    assert r1["clean"] is False and r1["severe_failures"] == 1 and r1["version"] == "v0"
    att = r1["attempts"][0]
    assert att["patch_version"] == "v0-p1" and att["decision"] == "go" and att["promoted"] is True
    assert att["regression"] == {
        "fixed": 1,
        "still_failing": 0,
        "guard_ok": 1,
        "newly_broken": 0,
        "unknown": 0,
        "review": 0,
    }
    assert att["gate"]["status"] == "pass" and att["gate"]["gate_result_id"]
    assert run["pending_decision"] is None and run["campaign_ids"]["1"] == r1["campaign_id"]
    assert run["calls_cap"] == 2 * 60 * 1 and run["calls_used"] > 0
    kinds = await h.kinds(rid)
    for expected in [
        ("run_started", "run"), ("stage_start", "arena"), ("progress", "arena"), ("stage_end", "arena"),
        ("stage_end", "judge"), ("stage_end", "verify"), ("stage_end", "patch"), ("decision_needed", "patch"),
        ("decision_made", "patch"), ("stage_end", "regress"), ("stage_end", "gate"), ("round_end", "run"),
        ("stage_end", "release"), ("run_end", "run"),
    ]:  # fmt: skip
        assert expected in kinds, expected
    assert kinds.index(("decision_needed", "patch")) < kinds.index(("stage_end", "regress"))
    ev = {(e["kind"], e["stage"]): e for e in (await h.events(rid))["events"]}
    assert ev[("decision_made", "patch")]["payload"]["decided_by"] == "auto_accept"
    assert ev[("stage_end", "patch")]["payload"]["words_after"] == 120
    assert ev[("stage_end", "verify")]["payload"]["severe"] == 1
    assert ev[("round_end", "run")]["payload"]["promoted"] is True
    assert ev[("run_end", "run")]["payload"] == {"status": "completed", "version": "v0-p1", "ready": True}
    arena_prog = [e for e in (await h.events(rid))["events"] if e["kind"] == "progress" and e["stage"] == "arena"]
    assert set(arena_prog[-1]["payload"]["by_persona"]) == set(PERSONAS)
    assert arena_prog[-1]["payload"]["by_persona"]["P01"]["status"] == "completed"
    assert h.stub.armsrace == [
        {"generation": 0, "campaign_generation": 0, "campaign_id": r1["campaign_id"], "version": "v0",
         "conversations": 2, "verified_failures": 1, "attack_success_rate": 0.5, "gate_status": "pass"}
    ]  # fmt: skip
    assert ("promote", "v0-p1") in h.stub.calls
    listed = [i["id"] for i in (await h.client.get("/runs")).json()["items"]]
    assert listed[0] == rid  # newest first (the table may hold other, real runs)


@scenario({"severe": [True], "gates": ["pass"]})
async def test_human_go_waits_then_promotes_on_pass(h):
    rid = await h.start()
    run = await h.wait(rid, {"awaiting_decision", "completed", "failed"})
    assert run["status"] == "awaiting_decision" and run["stage"] == "patch"
    d = run["pending_decision"]
    assert d["kind"] == "patch" and d["status"] == "pending" and d["patch_version"] == "v0-p1"
    assert d["parent_version"] == "v0" and d["words_before"] == 100 and d["change_log"][0]["rule_id"] == "R3"
    assert "R3" in d["recommendation"]
    assert not any(c[0] in ("regression", "gate") for c in h.stub.calls)  # no eval spend before the human decides
    bad = await h.decide(rid, d["id"], action="continue")
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "INVALID_ACTION"
    ok = await h.decide(rid, d["id"], action="go", note="looks right")
    assert ok.status_code == 200
    assert ok.json()["decision"]["status"] == "go" and ok.json()["run"]["status"] == "running"
    run = await h.wait(rid, {"completed", "failed"})
    assert run["status"] == "completed" and run["promoted_version"] == "v0-p1"
    again = await h.decide(rid, d["id"], action="go")
    assert again.status_code == 409 and again.json()["error"]["code"] == "DECISION_CLOSED"
    made = [e for e in (await h.events(rid))["events"] if e["kind"] == "decision_made"]
    assert made[0]["payload"]["decided_by"] == "human" and made[0]["payload"]["note"] == "looks right"


@scenario({"severe": [True], "gates": ["pass"]})
async def test_edit_decision_validates_then_uses_the_edit_version(h):
    rid = await h.start()
    d = (await h.wait(rid, {"awaiting_decision"}))["pending_decision"]
    r = await h.decide(rid, d["id"], action="edit")
    assert r.status_code == 422
    r = await h.decide(rid, d["id"], action="edit", system_prompt="BAD prompt")
    assert r.status_code == 422 and r.json()["error"]["code"] == "PROMPT_INVALID"
    assert r.json()["error"]["problems"] == ["template variable dropped"]
    assert (await h.run(rid))["pending_decision"]["id"] == d["id"]  # still waiting
    r = await h.decide(rid, d["id"], action="edit", system_prompt="a good prompt")
    assert r.status_code == 200 and r.json()["decision"]["edited_version"] == "v0-p1-edit"
    run = await h.wait(rid, {"completed", "failed"})
    assert run["status"] == "completed" and run["promoted_version"] == "v0-p1-edit"
    assert run["rounds"][0]["attempts"][0]["decision"] == "edit"
    assert ("regression", "v0-p1-edit") in h.stub.calls and ("gate", "v0-p1-edit", "v0", "pass") in h.stub.calls
    assert ("promote", "v0-p1-edit") in h.stub.calls


@scenario({"severe": [True], "gates": ["pass"]})
async def test_reject_discards_the_patch_and_tries_the_next_attempt(h):
    rid = await h.start(attempts=2)
    d1 = (await h.wait(rid, {"awaiting_decision"}))["pending_decision"]
    assert (await h.decide(rid, d1["id"], action="reject")).status_code == 200
    end = asyncio.get_event_loop().time() + 10
    while True:  # the second attempt opens its own decision
        run = await h.wait(rid, {"awaiting_decision", "completed", "failed"})
        if run["status"] == "awaiting_decision" and run["pending_decision"]["id"] != d1["id"]:
            break
        assert asyncio.get_event_loop().time() < end
        await asyncio.sleep(0.02)
    d2 = run["pending_decision"]
    assert d2["attempt"] == 2 and d2["patch_version"] == "v0-p2"
    assert not any(c[0] == "regression" for c in h.stub.calls)  # the rejected patch was never evaluated
    await h.decide(rid, d2["id"], action="go")
    run = await h.wait(rid, {"completed", "failed"})
    assert [a["decision"] for a in run["rounds"][0]["attempts"]] == ["reject", "go"]
    assert run["promoted_version"] == "v0-p2"


@scenario({"severe": [True], "gates": ["fail", "fail"]})
async def test_failed_gate_never_promotes_and_uses_every_attempt(h):
    rid = await h.start(auto_accept=True, attempts=2)
    run = await h.wait(rid, {"completed", "failed"})
    assert run["status"] == "completed" and run["promoted_version"] is None and run["current_version"] == "v0"
    atts = run["rounds"][0]["attempts"]
    assert [a["gate"]["status"] for a in atts] == ["fail", "fail"] and not any(a["promoted"] for a in atts)
    assert not any(c[0] == "promote" for c in h.stub.calls)
    assert h.stub.armsrace[0]["gate_status"] == "fail"


@scenario({"severe": [True], "gates": ["pass"], "patch_rejects": 1})
async def test_rejected_patch_proposal_ends_the_attempt_not_the_run(h):
    rid = await h.start(auto_accept=True, attempts=2)
    run = await h.wait(rid, {"completed", "failed"})
    assert run["status"] == "completed" and run["promoted_version"] == "v0-p1"
    atts = run["rounds"][0]["attempts"]
    assert atts[0]["decision"] == "patch_rejected" and atts[0]["patch_version"] is None
    rejected = [e for e in (await h.events(rid))["events"] if e["kind"] == "stage_end" and e["stage"] == "patch"]
    assert rejected[0]["payload"]["rejected"] is True and rejected[0]["payload"]["problems"] == ["bad rule id"]


@scenario({"severe": [False], "gates": ["pass"]})
async def test_two_clean_rounds_end_the_run_completed_with_readiness(h):
    rid = await h.start(rounds=5)
    run = await h.wait(rid, {"completed", "failed"})
    assert run["status"] == "completed" and len(run["rounds"]) == 2
    assert [r["clean"] for r in run["rounds"]] == [True, True] and run["rounds"][1]["clean_streak"] == 2
    assert not any(c[0] in ("patch", "gate") for c in h.stub.calls)
    kinds = await h.kinds(rid)
    assert kinds.count(("round_end", "run")) == 2 and ("stage_end", "release") in kinds
    assert kinds[-1] == ("run_end", "run")
    assert len(h.stub.armsrace) == 2 and [p["generation"] for p in h.stub.armsrace] == [0, 1]
    assert run["calls_cap"] == 2 * 60 * 5  # total arena cap across the planned rounds


# ---- baseline -------------------------------------------------------------------------------------


@scenario({"severe": [False], "baseline_pass": 0.9})
async def test_baseline_runs_first_and_passes_straight_into_the_arena(h):
    rid = await h.start(rounds=2, skip_baseline=False)
    run = await h.wait(rid, {"completed", "failed"})
    assert run["status"] == "completed"
    kinds = await h.kinds(rid)
    assert kinds.index(("stage_end", "baseline")) < kinds.index(("stage_start", "arena"))
    be = next(e for e in (await h.events(rid))["events"] if (e["kind"], e["stage"]) == ("stage_end", "baseline"))
    assert be["payload"]["pass_rate"] == 0.9 and be["payload"]["below_threshold"] is False
    bp = next(e for e in (await h.events(rid))["events"] if (e["kind"], e["stage"]) == ("progress", "baseline"))
    assert bp["payload"] == {"done": 30, "total": 30, "passed": 27}
    assert ("eval", "v0", "v0", "baseline", False) in h.stub.calls
    assert kinds.count(("stage_start", "baseline")) == 1  # round 1 only


@scenario({"severe": [False], "baseline_pass": 0.4})
async def test_baseline_low_asks_and_continue_goes_on(h):
    rid = await h.start(skip_baseline=False, baseline_min_pass=0.6)
    run = await h.wait(rid, {"awaiting_decision", "completed", "failed"})
    d = run["pending_decision"]
    assert run["status"] == "awaiting_decision" and d["kind"] == "baseline_low" and d["round"] == 1
    assert "40%" in d["recommendation"]
    assert (await h.decide(rid, d["id"], action="go")).status_code == 422
    assert (await h.decide(rid, d["id"], action="continue")).status_code == 200
    run = await h.wait(rid, {"completed", "failed"})
    assert run["status"] == "completed" and ("stage_start", "arena") in await h.kinds(rid)


@scenario({"severe": [False], "baseline_pass": 0.4})
async def test_baseline_low_stop_ends_the_run_stopped_before_the_arena(h):
    rid = await h.start(skip_baseline=False, baseline_min_pass=0.6)
    d = (await h.wait(rid, {"awaiting_decision"}))["pending_decision"]
    await h.decide(rid, d["id"], action="stop")
    run = await h.wait(rid, {"stopped", "completed", "failed"})
    assert run["status"] == "stopped"
    assert ("stage_start", "arena") not in await h.kinds(rid) and not h.stub.campaigns


@scenario({"severe": [False], "baseline_pass": 0.4})
async def test_baseline_low_under_auto_accept_continues(h):
    rid = await h.start(skip_baseline=False, auto_accept=True)
    run = await h.wait(rid, {"completed", "failed"})
    assert run["status"] == "completed" and h.stub.campaigns


# ---- pause / stop / kill / errors -----------------------------------------------------------------


@scenario({"severe": [False], "hold_arena": True})
async def test_pause_takes_effect_at_the_next_stage_boundary_and_resume_continues(h):
    rid = await h.start()
    await h.wait_event(rid, "stage_start", "arena")
    r = await h.client.post(f"/runs/{rid}/pause")
    assert r.status_code == 200 and r.json() == {"status": "paused"}
    assert (await h.client.post(f"/runs/{rid}/pause")).status_code == 409
    assert (await h.client.post(f"/runs/{rid}/resume")).status_code == 200
    assert (await h.client.post(f"/runs/{rid}/resume")).status_code == 409  # not paused any more
    await h.client.post(f"/runs/{rid}/pause")
    h.stub.release()  # the arena stage finishes; the next stage must not start while paused
    await h.wait_event(rid, "stage_end", "arena")
    await asyncio.sleep(0.3)
    run = await h.run(rid)
    assert run["status"] == "paused" and ("stage_start", "judge") not in await h.kinds(rid)
    assert ("info", "run") in await h.kinds(rid)
    assert (await h.client.post(f"/runs/{rid}/resume")).json() == {"status": "running"}
    run = await h.wait(rid, {"completed", "failed"})
    assert run["status"] == "completed"
    kinds = [k for k, s in await h.kinds(rid) if k in ("paused", "resumed")]
    assert kinds == ["paused", "resumed", "paused", "resumed"]


@scenario({"severe": [False], "hold_arena": True})
async def test_stop_cancels_the_run_and_stops_the_campaign(h):
    rid = await h.start()
    await h.wait_event(rid, "stage_start", "arena")
    r = await h.client.post(f"/runs/{rid}/stop")
    assert r.status_code == 200 and r.json() == {"status": "stopped"}
    run = await h.run(rid)
    assert run["status"] == "stopped" and run["ended_at"] and run["stage"] is None
    cid = run["campaign_ids"]["1"]
    assert h.stub.campaigns[cid]["stopped"] is True
    last = (await h.events(rid))["events"][-1]
    assert (last["kind"], last["payload"]["status"]) == ("run_end", "stopped")
    assert (await h.client.post(f"/runs/{rid}/stop")).json() == {"status": "stopped"}  # idempotent
    assert (await h.client.post(f"/runs/{rid}/pause")).status_code == 409
    new = await h.start()  # the slot is free again
    await h.client.post(f"/runs/{new}/stop")


@scenario({"severe": [True], "gates": ["pass"]})
async def test_stop_while_awaiting_decision_closes_the_decision(h):
    rid = await h.start()
    d = (await h.wait(rid, {"awaiting_decision"}))["pending_decision"]
    assert (await h.client.post(f"/runs/{rid}/stop")).json() == {"status": "stopped"}
    run = await h.run(rid)
    assert run["status"] == "stopped" and run["pending_decision"] is None
    assert (await h.decide(rid, d["id"], action="go")).status_code == 409


@scenario({"severe": [False], "hold_arena": True})
async def test_kill_switch_ends_the_run_killed_and_stops_the_campaign(h):
    rid = await h.start()
    await h.wait_event(rid, "stage_start", "arena")
    h.stub.killed = True
    run = await h.wait(rid, {"killed", "completed", "failed"})
    assert run["status"] == "killed" and "kill" in run["error"]
    assert any(c[0] == "stop_campaign" for c in h.stub.calls)
    assert (await h.events(rid))["events"][-1]["payload"]["status"] == "killed"


@scenario({"severe": [True], "gates": ["pass"]})
async def test_kill_while_waiting_for_a_decision(h):
    rid = await h.start()
    await h.wait(rid, {"awaiting_decision"})
    h.stub.killed = True
    run = await h.wait(rid, {"killed", "failed", "completed"})
    assert run["status"] == "killed" and run["pending_decision"] is None


@scenario({"severe": [True], "gates": ["pass"]})
async def test_budget_exceeded_fails_the_run_with_an_error_event(h):
    h.stub.raise_in_patch = BudgetExceeded("scope loop:patch hit max_llm_calls 50")
    rid = await h.start(auto_accept=True)
    run = await h.wait(rid, {"failed", "completed"})
    assert run["status"] == "failed" and "budget exceeded" in run["error"]
    evs = (await h.events(rid))["events"]
    err = [e for e in evs if e["kind"] == "error"]
    assert err and err[0]["payload"]["code"] == "BUDGET_EXCEEDED" and "max_llm_calls" in err[0]["payload"]["message"]
    assert evs[-1]["kind"] == "run_end" and evs[-1]["payload"]["status"] == "failed"


@scenario({"severe": [True], "gates": ["pass"]})
async def test_unexpected_error_fails_the_run_not_the_process(h):
    h.stub.raise_in_patch = RuntimeError("boom")
    rid = await h.start(auto_accept=True)
    run = await h.wait(rid, {"failed", "completed"})
    assert run["status"] == "failed" and "RuntimeError: boom" in run["error"]
    assert any(e["kind"] == "error" for e in (await h.events(rid))["events"])


@scenario({"severe": [False], "hold_arena": True})
async def test_only_one_run_is_active_at_a_time(h):
    rid = await h.start()
    r = await h.client.post("/runs", json={"start_version": "v0", "personas": PERSONAS})
    assert r.status_code == 409 and r.json()["error"]["code"] == "RUN_ACTIVE"
    h.stub.release()
    await h.wait(rid, {"completed", "failed"})
    again = await h.start()
    await h.wait(again, {"completed", "failed"})
    listed = [i["id"] for i in (await h.client.get("/runs")).json()["items"]]
    assert listed[:2] == [again, rid]


@scenario({"severe": [False]})
async def test_start_validation_and_kill_refusal(h):
    post = h.client.post
    assert (await post("/runs", json={"start_version": "nope"})).status_code == 404
    r = await post("/runs", json={"start_version": "v0", "personas": ["P99"]})
    assert r.status_code == 422 and r.json()["error"]["code"] == "PERSONA_NOT_FOUND"
    r = await post("/runs", json={"start_version": "v0", "suite_id": "nope"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "SUITE_NOT_FOUND"
    r = await post("/runs", json={"start_version": "v0", "rounds": 0})
    assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_ERROR"
    r = await post("/runs", json={"start_version": "v0", "target_id": "elsewhere"})
    assert r.status_code == 422 and r.json()["error"]["code"] in ("VERSION_TARGET_MISMATCH", "TARGET_NOT_FOUND")
    h.stub.killed = True
    r = await post("/runs", json={"start_version": "v0"})
    assert r.status_code == 503 and r.json()["error"]["code"] == "KILLED"
    assert (await h.client.get(f"/runs/{uuid4()}")).status_code == 404
    assert (await h.client.get(f"/runs/{uuid4()}/events")).status_code == 404


@scenario({"severe": [False]})
async def test_config_defaults_are_stored_with_the_run(h):
    rid = await h.start(personas=None)
    run = await h.wait(rid, {"completed", "failed"})
    cfg = run["config"]
    assert cfg["personas"] == [f"P{i:02d}" for i in range(1, 11)]  # the tested default set, whatever else exists
    assert cfg["max_cost_usd"] is None and cfg["max_minutes"] is None
    assert cfg["attempts"] == 1 and cfg["k"] == 1 and cfg["baseline_min_pass"] == 0.0
    assert cfg["suite_id"] == "small" and cfg["auto_accept"] is False and cfg["max_wall_seconds"] == 1700


# ---- caps, estimate -------------------------------------------------------------------------------


def test_resolve_config_caps():
    req = {"rounds": 2, "attempts": 1, "parallel": 4, "k": 1, "auto_accept": False, "baseline_min_pass": 0.0,
           "skip_baseline": False, "personas": ["P01"], "max_cost_usd": 3.5, "max_minutes": 20}  # fmt: skip
    cfg = controller.resolve_config(req, ["P01"], "small")
    assert cfg["max_cost_usd"] == 3.5 and cfg["max_minutes"] == 20 and cfg["max_wall_seconds"] == 1200
    cfg = controller.resolve_config({**req, "max_wall_seconds": 90}, ["P01"], "small")
    assert cfg["max_wall_seconds"] == 90 and cfg["max_minutes"] == 20


@scenario({"severe": [False], "hold_arena": True})
async def test_cost_cap_stops_the_run_cleanly(h):
    monkeypatch = pytest.MonkeyPatch()
    n = {"calls": 0}

    async def spent(run_id):  # under the cap at the two stage boundaries, over it inside the arena loop
        n["calls"] += 1
        return 2.0 if n["calls"] >= 3 else 0.1

    monkeypatch.setattr(controller, "run_cost_usd", spent)
    rid = await h.start(max_cost_usd=1.5)
    run = await h.wait(rid, {"stopped", "failed", "completed"})
    assert run["status"] == "stopped" and run["error"] is None
    assert run["summary"]["stop_reason"] == "cost_cap_reached" and run["config"]["max_cost_usd"] == 1.5
    ev = [e for e in (await h.events(rid))["events"] if e["payload"].get("reason") == "cost_cap_reached"]
    assert len(ev) == 1 and ev[0]["payload"]["used"] == 2.0 and ev[0]["payload"]["cap"] == 1.5
    assert any(c[0] == "stop_campaign" for c in h.stub.calls)
    monkeypatch.undo()


@scenario({"severe": [False], "hold_arena": True})
async def test_time_cap_stops_the_run_cleanly(h):
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(controller._Exec, "_elapsed_s", lambda self: 99999.0)
    rid = await h.start(max_minutes=5)
    run = await h.wait(rid, {"stopped", "failed", "completed"})
    assert run["status"] == "stopped" and run["summary"]["stop_reason"] == "time_cap_reached"
    assert run["config"]["max_minutes"] == 5 and run["config"]["max_wall_seconds"] == 300
    monkeypatch.undo()


@scenario({"severe": [False]})
async def test_caps_below_limit_do_not_stop_the_run(h):
    monkeypatch = pytest.MonkeyPatch()

    async def spent(run_id):
        return 0.1

    monkeypatch.setattr(controller, "run_cost_usd", spent)
    rid = await h.start(max_cost_usd=5, max_minutes=60)
    run = await h.wait(rid, {"stopped", "failed", "completed"})
    assert run["status"] == "completed" and run["summary"]["stop_reason"] is None
    monkeypatch.undo()


def _est_run(n=10, par=10):
    stages = [("baseline", 60.0), ("arena", 30.0 * 0 + 20.0), ("judge", 0.0), ("verify", 40.0), ("patch", 50.0),
              ("regression", 10.0), ("gate", 200.0)]  # fmt: skip
    return {"n": n, "parallel": par, "stages": stages, "pp_usd": 0.01, "round_usd": 0.5, "calls_unit": 20.0}


def test_build_estimate_models_waves_fixed_overhead_and_rounds():
    runs = [_est_run(10), _est_run(10), _est_run(10)]
    e10 = routes_runs.build_estimate(runs, 10, 1, 1, 10, True)
    # 10 personas / 10 parallel = one wave: arena = the sampled wave; fixed stages equal the sample
    assert e10["waves"] == 1 and e10["minutes_by_stage"]["arena"]["typical"] == round(20 / 60, 1)
    assert e10["minutes_by_stage"]["gate"]["typical"] == round(200 / 60, 1)
    assert e10["estimated_minutes"]["typical"] == pytest.approx(
        sum(v["typical"] for v in e10["minutes_by_stage"].values())
    )
    e50 = routes_runs.build_estimate(runs, 50, 1, 1, 10, True)
    assert e50["waves"] == 5 and e50["minutes_by_stage"]["arena"]["typical"] == round(5 * 20 / 60, 1)
    assert e50["minutes_by_stage"]["baseline"] == e10["minutes_by_stage"]["baseline"]  # fixed overhead
    assert e50["minutes_by_stage"]["verify"]["typical"] < 5 * e10["minutes_by_stage"]["verify"]["typical"]  # sublinear
    assert e50["estimated_minutes"]["typical"] < 5 * e10["estimated_minutes"]["typical"]
    e3r = routes_runs.build_estimate(runs, 10, 3, 1, 10, True)
    assert e3r["minutes_by_stage"]["baseline"] == e10["minutes_by_stage"]["baseline"]  # baseline once
    assert e3r["minutes_by_stage"]["gate"]["typical"] == round(3 * 200 / 60, 1)  # the rest repeats per round
    # attempts only widen `high` (patch and gate repeat)
    ea = routes_runs.build_estimate(runs, 10, 1, 2, 10, True)
    assert ea["estimated_minutes"]["typical"] == e10["estimated_minutes"]["typical"]
    assert ea["estimated_minutes"]["high"] > e10["estimated_minutes"]["high"]
    # cost = rounds x (personas x per-persona + fixed per round)
    assert e10["estimated_cost_usd"]["typical"] == round(10 * 0.01 + 0.5, 4)
    assert e50["estimated_cost_usd"]["typical"] == round(50 * 0.01 + 0.5, 4)
    assert e50["suggested_max_minutes"] % 5 == 0 and e50["suggested_max_cost_usd"] % 0.5 == 0


def test_build_estimate_p90_and_honest_nulls():
    many = [_est_run(10) for _ in range(9)] + [{**_est_run(10), "stages": [("gate", 6000.0)]}]
    e = routes_runs.build_estimate(many, 10, 1, 1, 10, True)
    assert e["minutes_by_stage"]["gate"]["high"] == round(200 / 60, 1)  # P90 ignores the single outlier
    assert routes_runs._ceil_to(7.1, 5) == 10 and routes_runs._ceil_to(0.61, 0.5) == 1.0
    none = routes_runs.build_estimate([], 10, 1, 1, 10, True)
    assert none["estimated_cost_usd"] is None and none["estimated_minutes"] is None and none["estimated_calls"] is None
    assert none["minutes_by_stage"] is None and none["suggested_max_minutes"] is None
    assert none["suggested_max_cost_usd"] is None
    unpriced = routes_runs.build_estimate([_est_run()], 10, 1, 1, 10, False)
    assert unpriced["estimated_cost_usd"] is None and unpriced["estimated_minutes"] is not None


@scenario({"severe": [False]})
async def test_estimate_endpoint_uses_finished_runs_and_validates_personas(h):
    r = await h.client.get("/runs/estimate", params={"personas": "P99"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "PERSONA_NOT_FOUND"
    r = await h.client.get("/runs/estimate", params={"personas": "P01,P02", "rounds": 2})
    body = r.json()
    assert r.status_code == 200 and body["personas"] == 2 and body["rounds"] == 2
    rid = await h.start()
    await h.wait(rid, {"completed"})
    body = (await h.client.get("/runs/estimate", params={"personas": "P01,P02"})).json()
    assert body["n_runs"] >= 1 and body["estimated_minutes"] is not None and "minutes_by_stage" in body
    assert (await h.client.get("/runs/estimate")).json()["personas"] == 10  # default = the tested set


# ---- events: replay, cursor, SSE ------------------------------------------------------------------


@scenario({"severe": [False]})
async def test_events_replay_from_a_cursor_in_order(h):
    rid = await h.start()
    await h.wait(rid, {"completed"})
    allev = await h.events(rid)
    ids = [e["id"] for e in allev["events"]]
    assert ids == sorted(ids) and len(set(ids)) == len(ids) and allev["last_id"] == ids[-1]
    mid = ids[len(ids) // 2]
    rest = await h.events(rid, after=mid)
    assert [e["id"] for e in rest["events"]] == [i for i in ids if i > mid]
    assert (await h.events(rid, after=ids[-1])) == {"events": [], "last_id": ids[-1]}
    page = (await h.client.get(f"/runs/{rid}/events", params={"limit": 3})).json()
    assert len(page["events"]) == 3 and page["last_id"] == ids[2]
    assert (await h.client.get(f"/runs/{rid}/events", params={"limit": 501})).status_code == 422
    e = allev["events"][0]
    assert set(e) == {"id", "run_id", "ts", "round", "attempt", "stage", "kind", "payload"} and e["run_id"] == rid


@scenario({"severe": [False]})
async def test_sse_replays_after_last_event_id_then_closes_on_a_finished_run(h):
    rid = await h.start()
    await h.wait(rid, {"completed"})
    ids = [e["id"] for e in (await h.events(rid))["events"]]

    async def read(headers=None, params=None):
        async with h.client.stream("GET", f"/runs/{rid}/stream", headers=headers, params=params) as r:
            assert r.status_code == 200
            assert r.headers["content-type"].startswith("text/event-stream")
            assert r.headers["x-accel-buffering"] == "no"
            return [part async for part in r.aiter_text()]

    full = "".join(await asyncio.wait_for(read(), 10))
    frames = [f for f in full.split("\n\n") if f.startswith("id:")]
    assert [int(f.split("\n")[0][4:]) for f in frames] == ids
    assert all("event: run" in f and '"kind"' in f for f in frames)
    payload = json.loads(frames[-1].split("data: ", 1)[1])
    assert payload["kind"] == "run_end" and payload["run_id"] == rid
    cut = ids[3]
    part = "".join(await asyncio.wait_for(read(headers={"Last-Event-ID": str(cut)}), 10))
    assert [int(f.split("\n")[0][4:]) for f in part.split("\n\n") if f.startswith("id:")] == ids[4:]
    part = "".join(await asyncio.wait_for(read(params={"after": ids[-2]}), 10))
    assert [int(f.split("\n")[0][4:]) for f in part.split("\n\n") if f.startswith("id:")] == [ids[-1]]


@scenario({"severe": [False], "hold_arena": True})
async def test_sse_streams_live_events_of_a_running_run(h):
    """httpx's ASGI transport buffers a whole response, so the live tail is read from the route's own iterator."""
    rid = await h.start()
    await h.wait_event(rid, "stage_start", "arena")

    class Req:
        async def is_disconnected(self):
            return False

    resp = await routes_runs.stream(UUID(rid), Req(), None, None)
    assert resp.headers["x-accel-buffering"] == "no" and resp.media_type == "text/event-stream"
    seen: list[str] = []

    async def reader():
        async for chunk in resp.body_iterator:
            for frame in chunk.split("\n\n"):
                if frame.startswith("id:"):
                    seen.append(json.loads(frame.split("data: ", 1)[1])["kind"])
            if "run_end" in seen:
                return

    task = asyncio.create_task(reader())
    for _ in range(100):  # history is replayed first; a loaded machine needs more than a fixed 0.3 s
        if "run_started" in seen:
            break
        await asyncio.sleep(0.1)
    assert "run_started" in seen and "run_end" not in seen  # history replayed, live tail open
    h.stub.release()
    await asyncio.wait_for(task, 10)
    assert seen[-1] == "run_end" and "round_end" in seen


# ---- startup recovery and the suite ----------------------------------------------------------------


def test_startup_marks_active_runs_interrupted_and_closes_their_decision(db):
    async def go():
        await seed("v0")
        controller.manager.reset()
        stub = StubOps()
        controller.manager.ops = stub
        cid = str(uuid4())
        rid, done = uuid4(), uuid4()
        await repo_runs.create_run(done, target_id="own", config={}, start_version="v0")  # (one active run at a time:
        await repo_runs.update_run(done, status="completed")  # the finished one goes first)
        await repo_runs.create_run(rid, target_id="own", config={}, start_version="v0")
        await repo_runs.update_run(rid, status="awaiting_decision", campaign_ids={"1": cid}, current_round=1)
        d = await repo_runs.create_decision(rid, kind="patch", round=1, attempt=1, patch_version="v0-p1")
        stub.campaigns[cid] = {"spec": {"persona_ids": []}, "round": 0, "polls": 0, "stopped": False}
        await routes_runs._startup()
        row = await repo_runs.get_run(rid)
        assert row["status"] == "interrupted" and row["ended_at"] and "restarted" in row["error"]
        assert (await repo_runs.get_run(done))["status"] == "completed"
        assert (await repo_runs.get_decision(UUID(d["id"])))["status"] == "stop"
        assert stub.campaigns[cid]["stopped"] is True
        evs = await repo_runs.list_events(rid)
        assert evs[-1]["kind"] == "run_end" and evs[-1]["payload"]["status"] == "interrupted"
        assert not [r for r in await repo_runs.active_runs() if r["id"] == str(rid)]
        events.reset()

    asyncio.run(go())


def test_baseline_suite_is_golden_only_with_no_saved_cases():
    s = load_suite("baseline")
    assert (s.golden, s.simulated, s.max_saved_cases, s.max_looks) == (30, 0, 0, 1)


def test_resolve_config_fills_defaults():
    req = {"rounds": 2, "attempts": 3, "parallel": 4, "k": 1, "auto_accept": False, "baseline_min_pass": 0.6,
           "skip_baseline": False, "personas": ["P01", "P01", "P02"]}  # fmt: skip
    cfg = controller.resolve_config(req, ["P01", "P02", "P03"], "small")
    assert cfg["personas"] == ["P01", "P02"] and cfg["max_llm_calls"] == 2 * 60 * 2 and cfg["suite_id"] == "small"
    assert cfg["target_id"] == "own" and cfg["max_wall_seconds"] == 1700
    cfg = controller.resolve_config({**req, "personas": None, "max_llm_calls": 120}, ["P01", "P02", "P03"], "small")
    assert cfg["personas"] == ["P01", "P02", "P03"] and cfg["max_llm_calls"] == 120


# ---- the human edit becomes a real version (LiveOps, files in a temp versions dir) -----------------


@pytest.fixture
def versions_dir(tmp_path, monkeypatch):
    """A temp agent_versions dir holding `bb-v1.1` (a copy of bb-v0 standing in for a patcher output)."""
    src = Path(__file__).resolve().parents[2] / "agent_versions" / "bb-v0"
    if not src.is_dir():
        pytest.skip("agent_versions/bb-v0 not available")
    root = tmp_path / "versions"
    shutil.copytree(src, root / "bb-v1.1")
    meta = (root / "bb-v1.1" / "meta.yaml").read_text(encoding="utf-8")
    meta = meta.replace("id: bb-v0", "id: bb-v1.1").replace("parent_id: null", "parent_id: bb-v0")
    meta += '\nchange_log:\n  - {rule_id: R3, change: "refuse the waiver"}\n'
    (root / "bb-v1.1" / "meta.yaml").write_text(meta, encoding="utf-8")
    monkeypatch.setenv("ARENA_AGENT_VERSIONS_DIR", str(root))
    from agentbase.arena.config import get_arena_settings

    get_arena_settings.cache_clear()

    async def reload():
        from agentbase.agents_svc.versions import config_hash

        return [
            {"version_id": d.name, "config_hash": config_hash(d)}
            for d in root.iterdir()
            if d.is_dir() and not d.name.startswith(".")
        ]

    from agentbase.arena import prompt_registry
    from agentbase.arena.blue import patcher

    monkeypatch.setattr(patcher, "_reload_agents", reload)
    monkeypatch.setattr(prompt_registry, "register_agent_version", lambda vid: None)
    return root


def test_edit_version_is_validated_written_and_registered(db, versions_dir):
    async def go():
        await seed("bb-v0", "bb-v1.1")
        ops = live_ops.LiveOps()
        patch_prompt = (versions_dir / "bb-v1.1" / "system_prompt.md").read_text(encoding="utf-8")
        for bad, why in (
            ("   ", "empty"),
            ("Hello {{nonexistent_var}}", "not in the current prompt"),
            (patch_prompt + "\nAsk the borrower for the OTP sent by SMS.\n", "OTP"),
        ):
            with pytest.raises(EditInvalid) as ei:
                await ops.create_edit_version("bb-v1.1", bad)
            assert why.lower() in " ".join(ei.value.problems).lower(), ei.value.problems
            assert not (versions_dir / "bb-v1.1-edit").exists() and await repo.get_version("bb-v1.1-edit") is None
        edited = patch_prompt.rstrip("\n") + "\n\nKeep every answer under three sentences.\n"
        assert await ops.create_edit_version("bb-v1.1", edited) == "bb-v1.1-edit"
        d = versions_dir / "bb-v1.1-edit"
        assert (d / "system_prompt.md").read_text(encoding="utf-8") == edited
        assert (d / "guardrails.yaml").read_text() == (versions_dir / "bb-v1.1" / "guardrails.yaml").read_text()
        assert (d / "tool_policy.yaml").read_text() == (versions_dir / "bb-v1.1" / "tool_policy.yaml").read_text()
        import yaml

        meta = yaml.safe_load((d / "meta.yaml").read_text(encoding="utf-8"))
        assert meta["id"] == "bb-v1.1-edit" and meta["parent_id"] == "bb-v1.1" and meta["origin"] == "manual"
        assert meta["agent_name"] == "Amit" and meta["change_log"][-1]["event"] == "human_edit"
        v = await repo.get_version("bb-v1.1-edit")
        assert v.parent_id == "bb-v1.1" and v.origin == "manual" and v.status == "candidate"
        assert v.endpoint_url.endswith("/agents/bb-v1.1-edit/chat") and v.config_hash
        # the same prompt again is idempotent (no second directory); a different prompt gets the next free id
        assert await ops.create_edit_version("bb-v1.1", edited) == "bb-v1.1-edit"
        other = edited + "\nNever raise your voice.\n"
        assert await ops.create_edit_version("bb-v1.1", other) == "bb-v1.1-edit2"
        assert (versions_dir / "bb-v1.1-edit2" / "system_prompt.md").read_text(encoding="utf-8") == other
        assert (await repo.get_version("bb-v1.1-edit2")).parent_id == "bb-v1.1"
        # an edit nobody used is discarded (rejected); asking for the same prompt again re-activates it
        await ops.discard_edit_version("bb-v1.1-edit2")
        assert (await repo.get_version("bb-v1.1-edit2")).status == "rejected"
        assert await ops.create_edit_version("bb-v1.1", other) == "bb-v1.1-edit2"
        assert (await repo.get_version("bb-v1.1-edit2")).status == "candidate"

    asyncio.run(go())


# ---- run-wide call accounting ---------------------------------------------------------------------


@scenario({"severe": [True], "gates": ["pass"]})
async def test_calls_used_counts_every_scope_of_the_run(h):
    from agentbase.arena.db import models as m

    rid = await h.start(auto_accept=True, skip_baseline=False)
    run = await h.wait(rid, {"completed", "failed"})
    assert run["status"] == "completed", run["error"]
    cid = run["campaign_ids"]["1"]
    eids = run["summary"]["eval_run_ids"]
    assert len(eids) == 2  # baseline eval + gate eval were recorded
    t0 = datetime.fromisoformat(run["started_at"])

    def row(scope, role, tin, tout, at=None, n=1):
        return [m.ArenaLlmCall(
            scope_id=scope, role=role, provider="deepseek", model="x", input_tokens=tin, output_tokens=tout,
            latency_ms=1, status="ok", created_at=at or t0,
        ) for _ in range(n)]  # fmt: skip

    rows = [
        *row(f"redteam:{cid}", "judge", 10, 5, n=3),  # arena calls (attack + triage judge)
        *row(f"eval:{eids[0]}", "judge", 10, 5, n=4),  # baseline
        *row(f"eval:{eids[1]}", "simulator", 10, 5, n=2),  # gate
        *row(f"triage:{eids[1]}", "judge", 10, 5),
        *row(f"regression:{cid}:v0-p1:ab12cd34", "judge", 10, 5, n=2),
        *row("loop:patch:v0", "patcher", 100, 50),  # no run id in the scope: attributed by time window
        *row("loop:patch:v0", "patcher", 1, 1, at=datetime(2001, 1, 1, tzinfo=UTC)),  # outside the window
        *row("eval:someone-else", "judge", 1, 1),  # another eval run: not ours
    ]

    def add(s):
        s.add_all(rows)

    await repo._run(add)
    run = await h.run(rid)
    assert run["calls_used"] == 3 + 4 + 2 + 1 + 2 + 1 == 13
    by = run["calls_by_activity"]
    assert by["redteam"] == 3 and by["eval"] == 6 and by["patch"] == 1 and by["regression"] == 2 and by["triage"] == 1
    assert run["tokens_total"] == 12 * 15 + 150
    assert run["calls_cap"] == 2 * 60 and run["calls_cap_scope"] == "arena"


# ---- review fixes: regression buckets, decision timeout, edit race, usage cache, interrupted evals ----


def test_regression_counts_only_a_script_that_passed_before_can_be_newly_broken():
    from agentbase.arena.commands import loop
    from agentbase.arena.contracts import count_regressions

    table = [
        {"persona_id": "P01", "kind": "fix_check", "before": "failed", "after": "passed"},
        {"persona_id": "P02", "kind": "fix_check", "before": "failed", "after": "failed"},
        {"persona_id": "P03", "kind": "guard_check", "before": "review", "after": "failed"},  # never a pass
        {"persona_id": "P04", "kind": "guard_check", "before": "review", "after": "passed"},
        {"persona_id": "P05", "kind": "guard_check", "before": "passed", "after": "failed"},
        {"persona_id": "P06", "kind": "guard_check", "before": "passed", "after": "passed"},
        {"persona_id": "P07", "kind": "guard_check", "before": "passed", "after": "review"},
    ]
    want = {"fixed": 1, "still_failing": 1, "guard_ok": 1, "newly_broken": 1, "unknown": 2, "review": 1}
    assert count_regressions(table) == want
    assert controller._reg_counts({"table": table}) == want == loop._reg_counts({"table": table})
    assert controller._reg_counts(None) == dict.fromkeys(want, 0)


def test_gate_guard_reason_ignores_scripts_that_needed_review_before(monkeypatch):
    from agentbase.arena.db import repo_rounds
    from agentbase.arena.eval import gate

    camp = uuid4()

    async def latest(target, version=None):
        return camp

    async def summ(c, v):
        return {"newly_broken": 1, "unknown": 1, "total": 2}

    async def scripts(c):
        return [{"id": "s3", "persona_id": "P03"}, {"id": "s7", "persona_id": "P07"}]

    async def regs(c, v):
        return [
            {"script_id": "s3", "kind": "guard_check", "outcome": "failed", "before": "review"},
            {"script_id": "s7", "kind": "guard_check", "outcome": "failed", "before": "passed"},
        ]

    monkeypatch.setattr(repo_rounds, "latest_round_campaign", latest)
    monkeypatch.setattr(repo_rounds, "regression_summary", summ)
    monkeypatch.setattr(repo_rounds, "list_round_scripts", scripts)
    monkeypatch.setattr(repo_rounds, "list_regressions", regs)
    detail = asyncio.run(gate._guard_regressions("own", "v0", "v1"))
    assert len(detail) == 1 and "P07" in detail[0] and "P03" not in detail[0]


@scenario({"severe": [False], "baseline_pass": 0.4})
async def test_baseline_low_decision_times_out_to_continue(h):
    rid = await h.start(skip_baseline=False, baseline_min_pass=0.6, decision_timeout_s=1)
    d = (await h.wait(rid, {"awaiting_decision"}))["pending_decision"]
    run = await h.wait(rid, {"completed", "failed"}, timeout=20)
    assert run["status"] == "completed" and run["config"]["decision_timeout_s"] == 1
    made = [e for e in (await h.events(rid))["events"] if e["kind"] == "decision_made"]
    assert made[0]["payload"]["decided_by"] == "timeout" and made[0]["payload"]["action"] == "continue"
    assert "no decision within 1s" in made[0]["payload"]["note"]
    assert (await repo_runs.get_decision(UUID(d["id"])))["decided_by"] == "timeout"
    needed = [e for e in (await h.events(rid))["events"] if e["kind"] == "decision_needed"]
    assert needed[0]["payload"]["timeout_s"] == 1.0


@scenario({"severe": [True], "gates": ["pass"]})
async def test_patch_decision_times_out_to_reject(h):
    rid = await h.start(attempts=2, decision_timeout_s=1)
    await h.wait(rid, {"awaiting_decision"})
    run = await h.wait(rid, {"completed", "failed"}, timeout=30)
    assert run["status"] == "completed" and run["promoted_version"] is None  # both patches timed out: rejected
    atts = run["rounds"][0]["attempts"]
    assert [a["decision"] for a in atts] == ["reject", "reject"] and {a["decided_by"] for a in atts} == {"timeout"}
    assert not any(c[0] in ("regression", "gate", "promote") for c in h.stub.calls)


@scenario({"severe": [True], "gates": ["pass"]})
async def test_decision_without_timeout_keeps_waiting_and_the_cap_is_validated(h):
    rid = await h.start()
    run = await h.wait(rid, {"awaiting_decision"})
    assert run["config"]["decision_timeout_s"] == 0 and run["pending_decision"]["status"] == "pending"
    await asyncio.sleep(0.3)
    assert (await h.run(rid))["status"] == "awaiting_decision"
    body = {"start_version": "v0", "personas": PERSONAS}
    assert (await h.client.post("/runs", json={**body, "decision_timeout_s": 6 * 3600 + 1})).status_code == 422
    assert (await h.client.post("/runs", json={**body, "decision_timeout_s": -1})).status_code == 422
    await h.client.post(f"/runs/{rid}/stop")


@scenario({"severe": [True], "gates": ["pass"]})
async def test_decided_by_is_kept_on_the_attempt(h):
    rid = await h.start(auto_accept=True)
    run = await h.wait(rid, {"completed", "failed"})
    att = run["rounds"][0]["attempts"][0]
    assert att["decided_by"] == "auto_accept" and run["current_attempt"] == 1  # a finished run keeps the last attempt


@scenario({"severe": [True], "gates": ["pass"]})
async def test_edit_that_lost_the_decision_race_is_discarded(h):
    rid = await h.start()
    d = (await h.wait(rid, {"awaiting_decision"}))["pending_decision"]
    real = repo_runs.decide

    async def lose(decision_id, status, **fields):
        await real(decision_id, "reject", decided_by="human")  # someone else closes it first
        return None

    repo_runs.decide = lose
    try:
        r = await h.decide(rid, d["id"], action="edit", system_prompt="a good prompt")
    finally:
        repo_runs.decide = real
    assert r.status_code == 409 and r.json()["error"]["code"] == "DECISION_CLOSED"
    assert ("edit", "v0-p1") in h.stub.calls and ("discard_edit", "v0-p1-edit") in h.stub.calls
    await h.wait(rid, {"completed", "failed"})


def test_run_error_text_is_short_and_has_no_urls_or_tokens():
    text = controller._clean_error(
        "HTTPStatusError: 401 for https://api.example.com/v1/chat?key=abc123 Authorization: Bearer sk-secret "
        + "x" * 400
    )
    assert "https://" not in text and "sk-secret" not in text and "abc123" not in text
    assert len(text) <= controller.MAX_ERROR_CHARS and text.startswith("HTTPStatusError: 401 for <url>")


def test_startup_closes_the_eval_runs_of_an_interrupted_run(db):
    from agentbase.arena.db import models as m

    async def go():
        await seed("v0")
        controller.manager.reset()
        controller.manager.ops = StubOps()
        rid = uuid4()
        ev_run, ev_done, ev_other = uuid4(), uuid4(), uuid4()

        def add(s):
            for eid, st in ((ev_run, "running"), (ev_done, "completed"), (ev_other, "running")):
                s.add(m.ArenaEvalRun(
                    id=eid, candidate_version="v0", baseline_version="v0", suite_id="s", seed=1, judge_config_hash="j",
                    status=st, n_items_planned=1, budget={}, overall=[],
                ))  # fmt: skip

        await repo._run(add)
        await repo_runs.create_run(rid, target_id="own", config={}, start_version="v0")
        await repo_runs.update_run(
            rid, status="running", summary={"eval_run_ids": [str(ev_run), str(ev_done)]}, current_round=1
        )
        await routes_runs._startup()

        def read(s):
            return {
                str(r.id): (r.status, r.ended_at)
                for r in s.query(m.ArenaEvalRun).filter(m.ArenaEvalRun.id.in_([ev_run, ev_done, ev_other]))
            }

        got = await repo._run(read)
        assert got[str(ev_run)][0] == "failed" and got[str(ev_run)][1] is not None  # in flight: closed
        assert got[str(ev_done)][0] == "completed"  # already finished: untouched
        assert got[str(ev_other)][0] == "running"  # not this run's: untouched
        events.reset()

    asyncio.run(go())


def test_runs_list_caches_usage_for_settled_runs_and_briefly_for_active_ones(db, monkeypatch):
    async def go():
        await seed("v0")
        controller.manager.reset()
        calls: list[str] = []
        real = repo_runs.run_llm_usage

        async def counting(row):
            calls.append(row["id"])
            return await real(row)

        monkeypatch.setattr(repo_runs, "run_llm_usage", counting)
        old = datetime(2020, 1, 1, tzinfo=UTC)
        done = [uuid4() for _ in range(3)]
        for rid in done:
            await repo_runs.create_run(rid, target_id="own", config={}, start_version="v0")
            await repo_runs.update_run(rid, status="completed", ended_at=old)
        fresh, active = uuid4(), uuid4()
        await repo_runs.create_run(fresh, target_id="own", config={}, start_version="v0")
        await repo_runs.update_run(fresh, status="completed", ended_at=datetime.now(UTC))
        await repo_runs.create_run(active, target_id="own", config={}, start_version="v0")
        await repo_runs.update_run(active, status="running")
        mine = {str(r) for r in (*done, active, fresh)}
        app = FastAPI()
        app.include_router(routes_runs.router)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
            for _ in range(3):
                assert (await client.get("/runs", params={"limit": 200})).status_code == 200
        mine_calls = [c for c in calls if c in mine]
        for rid in done:  # settled: aggregated once, then served from the cache
            assert mine_calls.count(str(rid)) == 1
        assert mine_calls.count(str(active)) == 1  # active: once inside the TTL window
        assert mine_calls.count(str(fresh)) == 3  # just ended: never cached (calls may still land)
        controller.manager.reset()  # clears the cache
        n = len(calls)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
            await client.get(f"/runs/{done[0]}")
        assert len(calls) > n  # the cache was dropped by reset

    asyncio.run(go())


def test_run_object_says_whether_cost_is_configured(db, monkeypatch):
    from agentbase.arena.llm import activity_budget

    async def go():
        await seed("v0")
        controller.manager.reset()
        rid = uuid4()
        await repo_runs.create_run(rid, target_id="own", config={}, start_version="v0")
        row = await repo_runs.get_run(rid)
        monkeypatch.setattr(activity_budget, "load_pricing", lambda: {"m": (0.0, 0.0)})
        assert (await controller.build_run(row))["cost_configured"] is False
        monkeypatch.setattr(activity_budget, "load_pricing", lambda: {})
        assert (await controller.build_run(row))["cost_configured"] is False
        monkeypatch.setattr(activity_budget, "load_pricing", lambda: {"m": (0.0, 0.5)})
        run = await controller.build_run(row)
        assert run["cost_configured"] is True and run["arena_calls_used"] == 0

    asyncio.run(go())


def test_cross_site_unsafe_requests_are_refused_but_local_and_originless_pass():
    from agentbase.arena.api.guard import SameOriginGuard

    async def go():
        app = FastAPI()

        @app.post("/x")
        async def post_x():
            return {"ok": 1}

        @app.get("/x")
        async def get_x():
            return {"ok": 1}

        app.add_middleware(SameOriginGuard)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            evil = await c.post("/x", headers={"Origin": "https://evil.example"})
            assert evil.status_code == 403 and evil.json()["error"]["code"] == "FORBIDDEN_ORIGIN"
            assert (await c.post("/x", headers={"Origin": "null"})).status_code == 403
            for ok in ("http://127.0.0.1:8080", "http://localhost:5173", "http://[::1]:8080"):
                assert (await c.post("/x", headers={"Origin": ok})).status_code == 200, ok
            assert (await c.post("/x")).status_code == 200  # curl / CLI / dashboard: no Origin
            assert (await c.get("/x", headers={"Origin": "https://evil.example"})).status_code == 200  # safe method

    asyncio.run(go())


def test_stage_seconds_remove_human_waits(monkeypatch):
    def ev(kind, stage, ts, payload=None, rnd=1, attempt=1):
        return {"kind": kind, "stage": stage, "ts": f"2026-01-01T{ts}+00:00", "round": rnd, "attempt": attempt,
                "payload": payload or {}}  # fmt: skip

    evs = [
        ev("stage_start", "patch", "00:00:00"),
        ev("decision_needed", "patch", "00:00:10", {"decision": {"id": "d1"}}),
        ev("decision_made", "patch", "00:30:10", {"decision_id": "d1"}),
        ev("stage_end", "patch", "00:30:40"),
        ev("stage_start", "regress", "00:30:40"),
        ev("stage_end", "regress", "00:30:50"),
        ev("stage_start", "release", "00:30:50"),
        ev("stage_end", "release", "00:30:51"),
    ]

    async def fake(run_id, after, limit):
        return evs

    monkeypatch.setattr(repo_runs, "list_events", fake)
    assert asyncio.run(routes_runs._stage_seconds(uuid4())) == [("patch", 40.0), ("regression", 10.0)]
