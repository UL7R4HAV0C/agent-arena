"""Next-cycle decision: a round whose gate did not pass, with rounds left, asks the human before going on."""

import tests.arena.test_arena_runs as base
from tests.arena.test_arena_runs import scenario

H = base  # noqa: F841 - keeps the shared fixtures (db) importable
db = base.db


async def to_next_cycle(h, rid):
    """Answer patch decisions with go until the run asks the next-cycle question; return that decision."""
    for _ in range(300):
        d = (await h.wait(rid, {"awaiting_decision"}))["pending_decision"]
        if d is None:
            await base.asyncio.sleep(0.02)
        elif d["kind"] == "next_cycle":
            return d
        else:
            await h.decide(rid, d["id"], action="go")
            await base.asyncio.sleep(0.05)
    raise AssertionError("no next_cycle decision")


async def to_next_cycle_via_go(h, rid):
    """Answer the (single) patch decision with go, then let the next_cycle question time out."""
    d = (await h.wait(rid, {"awaiting_decision"}))["pending_decision"]
    assert d["kind"] == "patch"
    await h.decide(rid, d["id"], action="go")


async def _made(h, rid):
    return [e for e in (await h.events(rid))["events"] if e["kind"] == "decision_made"]


@scenario({"severe": [True], "gates": ["fail"]})
async def test_fail_with_rounds_left_pauses_and_exposes_the_gate(h):
    rid = await h.start(rounds=2)
    d = await to_next_cycle(h, rid)
    run = await h.run(rid)
    assert d["kind"] == "next_cycle" and d["round"] == 1 and run["current_round"] == 1
    g = d["gate"]
    assert g["verdict"] == "FAIL" and g["status"] == "fail" and g["rounds_left"] == 1
    assert g["failed_checks"] == [{"code": "X", "detail": "d"}] and "X: d" in g["reason"]
    kinds = await h.kinds(rid)
    assert kinds.index(("round_end", "run")) < kinds.index(("decision_needed", "gate"))
    await h.client.post(f"/runs/{rid}/stop")


@scenario({"severe": [True], "gates": ["fail"]})
async def test_next_round_continues_and_is_idempotent_409(h):
    rid = await h.start(rounds=2, auto_accept=False)
    d = await to_next_cycle(h, rid)
    bad = await h.decide(rid, d["id"], action="go")
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "INVALID_ACTION"
    ok = await h.decide(rid, d["id"], action="next_round", note="try again")
    assert ok.status_code == 200 and ok.json()["decision"]["status"] == "next_round"
    assert ok.json()["run"]["status"] == "running"
    again = await h.decide(rid, d["id"], action="next_round")
    assert again.status_code == 409 and again.json()["error"]["code"] == "DECISION_CLOSED"
    made = await _made(h, rid)
    nc = [e for e in made if e["payload"]["kind"] == "next_cycle"][0]
    assert nc["stage"] == "gate" and nc["payload"]["decided_by"] == "human" and nc["payload"]["action"] == "next_round"
    # round 2 started: a second patch decision appears
    run = await h.wait(rid, {"awaiting_decision"})
    assert run["current_round"] == 2 and run["pending_decision"]["kind"] == "patch"
    await h.client.post(f"/runs/{rid}/stop")


@scenario({"severe": [True], "gates": ["fail"]})
async def test_stop_ends_the_run_stopped_without_release(h):
    rid = await h.start(rounds=3)
    await to_next_cycle(h, rid)
    r = await h.client.post(f"/runs/{rid}/decision", json={"action": "stop"})  # id-less endpoint
    assert r.status_code == 200 and r.json()["decision"]["status"] == "stop"
    run = await h.wait(rid, {"stopped", "completed", "failed"})
    assert run["status"] == "stopped" and run["pending_decision"] is None and len(run["rounds"]) == 1
    assert run["summary"]["unresolved"] is True and run["summary"]["last_gate"] == "fail"
    kinds = await h.kinds(rid)
    assert ("stage_end", "release") not in kinds and kinds[-1] == ("run_end", "run")
    assert (await h.events(rid))["events"][-1]["payload"]["status"] == "stopped"
    again = await h.client.post(f"/runs/{rid}/decision", json={"action": "stop"})
    assert again.status_code == 409 and again.json()["error"]["code"] == "NO_PENDING_DECISION"


@scenario({"severe": [True], "gates": ["fail", "pass"]})
async def test_auto_accept_continues_and_logs_the_decision(h):
    rid = await h.start(rounds=2, auto_accept=True)
    run = await h.wait(rid, {"completed", "failed", "stopped"})
    assert run["status"] == "completed" and len(run["rounds"]) == 2 and run["promoted_version"]
    nc = [e for e in await _made(h, rid) if e["payload"]["kind"] == "next_cycle"]
    assert len(nc) == 1 and nc[0]["payload"]["decided_by"] == "auto_accept"
    assert nc[0]["payload"]["action"] == "next_round"
    assert run["summary"]["unresolved"] is False and run["summary"]["last_gate"] == "pass"


@scenario({"severe": [True], "gates": ["fail"]})
async def test_timeout_stops(h):
    rid = await h.start(rounds=2, decision_timeout_s=1, auto_accept=False)
    await to_next_cycle_via_go(h, rid)
    run = await h.wait(rid, {"stopped", "completed", "failed"}, timeout=30)
    assert run["status"] == "stopped"
    nc = [e for e in await _made(h, rid) if e["payload"]["kind"] == "next_cycle"]
    assert nc[0]["payload"]["decided_by"] == "timeout" and nc[0]["payload"]["action"] == "stop"


@scenario({"severe": [True], "gates": ["pass"]})
async def test_pass_gate_does_not_ask(h):
    rid = await h.start(rounds=2, auto_accept=True)
    run = await h.wait(rid, {"completed", "failed"})
    assert run["status"] == "completed"
    assert not [e for e in (await h.events(rid))["events"] if e["payload"].get("kind") == "next_cycle"]


@scenario({"severe": [True], "gates": ["fail"]})
async def test_last_round_fail_does_not_prompt_but_is_reported(h):
    rid = await h.start(rounds=1, auto_accept=False)
    d = (await h.wait(rid, {"awaiting_decision"}))["pending_decision"]
    await h.decide(rid, d["id"], action="go")
    run = await h.wait(rid, {"completed", "failed", "stopped", "awaiting_decision"})
    assert run["status"] == "completed" and run["summary"]["unresolved"] is True
    assert run["summary"]["last_gate"] == "fail"
    assert not [e for e in (await h.events(rid))["events"] if e["payload"].get("kind") == "next_cycle"]
    info = [e for e in (await h.events(rid))["events"] if e["kind"] == "info"]
    assert any("last round ended with gate fail" in e["payload"]["message"] for e in info)
