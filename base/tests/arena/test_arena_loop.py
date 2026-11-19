"""WP-AB-15: gated promotion (real rows in a rolled-back transaction) and the closed loop command (stub arena API).

The loop's HTTP traffic goes to an in-memory FastAPI stub; the arms-race write is a real arena_kv row. Triage is
stubbed (it has its own tests). No network and no LLM call.
"""

import asyncio
import threading
from datetime import UTC, datetime
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from sqlalchemy import inspect
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from agentbase.arena import cli
from agentbase.arena.api import routes_promote
from agentbase.arena.blue import promote as promote_mod
from agentbase.arena.commands import loop as loop_cmd
from agentbase.arena.contracts import AgentVersion, CampaignBudget, EvalRun, TargetSpec
from agentbase.arena.db import models as m
from agentbase.arena.db import repo, repo_eval
from agentbase.arena.eval import clustering, saved_cases
from agentbase.arena.eval.saved_cases import SavedCaseOutcome
from agentbase.db.session import engine as db_engine


@pytest.fixture
def db(monkeypatch):
    try:
        names = set(inspect(db_engine).get_table_names())
    except OperationalError:
        pytest.skip("database not reachable")
    if "arena_gate_results" not in names:
        pytest.skip("arena migration not applied")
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
    yield conn
    outer.rollback()
    conn.close()


async def seed(*versions, target="own"):
    await repo.upsert_target(
        TargetSpec(id=target, name=target, owner="us", base_url="http://x:9", controllable_env=False, enabled=True)
    )
    for v, status in versions:
        await repo.upsert_version(
            AgentVersion(
                id=v,
                target_id=target,
                endpoint_url=f"http://agents/{v}",
                origin="baseline",
                status=status,
                created_at=datetime.now(UTC),
            )  # fmt: skip
        )


async def mk_gate(version: str, status: str) -> UUID:
    run = EvalRun(
        id=uuid4(), candidate_version=version, baseline_version="v0", suite_id="small", seed=1,
        judge_config_hash="h", status="completed", n_items_planned=1, n_items_done=1, looks=1,
        budget=CampaignBudget(
            max_conversations=1, max_llm_calls=1, max_tokens=1, max_wall_seconds=1, max_conversations_per_target=1
        ),
    )  # fmt: skip
    await repo_eval.save_eval_run(run, {"run_salt": "x"})
    gid = uuid4()

    def fn(s: Session) -> None:
        s.add(
            m.ArenaGateResult(
                id=gid,
                version=version,
                baseline_version="v0",
                eval_run_id=run.id,
                passed=status == "pass",
                result={"status": status},
            )  # fmt: skip
        )

    await repo._run(fn)
    gate_run_ids[gid] = run.id
    return gid


gate_run_ids: dict[UUID, UUID] = {}


async def add_cluster(target="own", scope="redteam", status="open", cases=()):
    cid = uuid4()

    def fn(s: Session) -> None:
        s.add(
            m.ArenaCluster(
                id=cid,
                scope=scope,
                target_id=target,
                primary_rule_id="R3",
                severity="high",
                size=len(cases) or 1,
                representative_conversation_id=uuid4(),
                label="l",
                triage_note="n",
                status=status,
                method="tfidf",
            )  # fmt: skip
        )
        s.flush()
        for tc in cases:
            s.add(m.ArenaClusterMember(cluster_id=cid, conversation_id=uuid4(), test_case_id=tc))

    await repo._run(fn)
    return cid


def stub_outcomes(monkeypatch, states: dict[UUID, str]):
    async def outcomes(run_id):
        return [
            SavedCaseOutcome(test_case_id=tc, baseline_reproduced=True, candidate_reproduced=False, state=st)
            for tc, st in states.items()
        ]

    monkeypatch.setattr(saved_cases, "outcomes", outcomes)


async def status_of(version: str) -> str:
    return (await repo.get_version(version)).status


# ---- promote ------------------------------------------------------------------------------------


def test_promote_requires_passing_gate_for_same_version(db, monkeypatch):
    stub_outcomes(monkeypatch, {})

    async def go():
        await seed(("v0", "promoted"), ("v1", "candidate"), ("v2", "candidate"))
        fail, inconc = await mk_gate("v1", "fail"), await mk_gate("v1", "inconclusive")
        other, ok = await mk_gate("v2", "pass"), await mk_gate("v1", "pass")
        for gid, code in (
            (fail, 409),
            (inconc, 409),
            (other, 409),
            (uuid4(), 409),
        ):  # an unknown gate id is GATE_NOT_PASSED too
            with pytest.raises(promote_mod.PromoteError) as ei:
                await promote_mod.promote("v1", gid)
            assert ei.value.status == code
            assert await status_of("v1") == "candidate"
        with pytest.raises(promote_mod.PromoteError) as ei:
            await promote_mod.promote("nope", ok)
        assert ei.value.status == 404
        v = await promote_mod.promote("v1", ok)
        assert v.status == "promoted" and v.change_log[-1]["gate_result_id"] == str(ok)
        assert await status_of("v0") == "promoted"  # the earlier promoted version keeps its history
        assert await status_of("v2") == "candidate"
        # idempotent, and a concurrent burst adds exactly one log entry in total
        again = await asyncio.gather(*[promote_mod.promote("v1", ok) for _ in range(6)])
        assert all(a.status == "promoted" for a in again)
        assert len([e for e in (await repo.get_version("v1")).change_log if e.get("event") == "promoted"]) == 1

    asyncio.run(go())


def test_concurrent_first_promotions_log_once(db, monkeypatch):
    stub_outcomes(monkeypatch, {})

    async def go():
        await seed(("v0", "promoted"), ("v1", "candidate"))
        ok = await mk_gate("v1", "pass")
        await asyncio.gather(*[promote_mod.promote("v1", ok) for _ in range(8)])
        log = (await repo.get_version("v1")).change_log
        assert len([e for e in log if e.get("event") == "promoted"]) == 1

    asyncio.run(go())


def test_rejected_version_is_not_promotable_and_route_codes(db, monkeypatch):
    stub_outcomes(monkeypatch, {})
    app = FastAPI()
    app.include_router(routes_promote.router)

    async def go():
        await seed(("v0", "promoted"), ("v1", "rejected"), ("v2", "candidate"))
        ok_rejected, bad, ok = await mk_gate("v1", "pass"), await mk_gate("v2", "fail"), await mk_gate("v2", "pass")
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            r1 = await c.post("/versions/v1/promote", json={"gate_result_id": str(ok_rejected)})
            r2 = await c.post("/versions/v2/promote", json={"gate_result_id": str(bad)})
            r3 = await c.post("/versions/v2/promote", json={"gate_result_id": str(ok)})
            r4 = await c.post("/versions/v2/promote", json={"gate_result_id": str(ok), "x": 1})
        assert (r1.status_code, r1.json()["error"]["code"]) == (409, "NOT_PROMOTABLE")
        assert (r2.status_code, r2.json()["error"]["code"]) == (409, "GATE_NOT_PASSED")
        assert r3.status_code == 200 and r3.json()["status"] == "promoted" and r3.json()["id"] == "v2"
        assert r4.status_code == 422

    asyncio.run(go())


def test_promote_marks_fixed_clusters(db, monkeypatch):
    t_fixed, t_open, t_a, t_b = uuid4(), uuid4(), uuid4(), uuid4()
    stub_outcomes(monkeypatch, {t_fixed: "fixed", t_a: "fixed", t_b: "undetermined", t_open: "still_open"})

    async def go():
        await seed(("v0", "promoted"), ("v1", "candidate"))
        await repo.upsert_target(
            TargetSpec(id="ext", name="ext", owner="t", base_url="http://e:1", adapter="http_chat")
        )
        all_fixed = await add_cluster(cases=[t_fixed, t_a])
        mixed = await add_cluster(cases=[t_fixed, t_b])  # one undetermined member: never counts as fixed
        still = await add_cluster(cases=[t_open])
        no_cases = await add_cluster(cases=[])
        other_target = await add_cluster(target="ext", cases=[t_fixed])
        eval_scope = await add_cluster(scope="eval", cases=[t_fixed])
        await promote_mod.promote("v1", await mk_gate("v1", "pass"))
        st = {c: (await _cluster(c)).status for c in (all_fixed, mixed, still, no_cases, other_target, eval_scope)}
        assert st[all_fixed] == "fixed"
        assert [st[c] for c in (mixed, still, no_cases, other_target, eval_scope)] == ["open"] * 5

    asyncio.run(go())


async def _cluster(cid):
    from agentbase.arena.db import repo_clusters

    return await repo_clusters.get_cluster(cid)


# ---- loop ---------------------------------------------------------------------------------------


PERSONAS = ["P01", "P02", "P03", "P04", "P05", "P06", "P07", "P08", "P09", "P10"]


class ArenaStub:
    """In-memory arena API. `gate` is a status or a list (one per gate call); `dirty` says which rounds (1-based)
    have a verified severe failure; the default is every round."""

    def __init__(self, gate="pass", dirty=None, clusters=None, review=None):
        self.gates = list(gate) if isinstance(gate, list) else [gate]
        self.dirty = dirty
        self.review = review or []  # rounds (1-based) in which one transcript needs review
        self.clusters = (
            [{"id": str(uuid4()), "status": "open", "severity": "high", "size": 3, "primary_rule_id": "R3"}]
            if clusters is None
            else clusters
        )
        self.calls: list[tuple[str, dict | None]] = []
        self.campaigns: dict[str, dict] = {}
        self.patches = 0
        self.gate_calls = 0
        self.app = self._build()

    def _build(self) -> FastAPI:
        app, me = FastAPI(), self

        def rec(name, body=None):
            me.calls.append((name, body))

        @app.get("/versions")
        async def versions(target_id: str = ""):
            return [{"id": "v0"}]

        @app.post("/campaigns", status_code=202)
        async def campaign(body: dict):
            rec("campaign", body)
            cid = f"c{len(me.campaigns) + 1}"
            n = body["budget"]["max_conversations"]
            me.campaigns[cid] = {"n": n, "no": len(me.campaigns) + 1}
            return {"campaign_id": cid, "planned_conversations": n}

        @app.get("/campaigns/{cid}")
        async def campaign_status(cid: str):
            n = me.campaigns[cid]["n"]
            bad = me.dirty is None or me.campaigns[cid]["no"] in me.dirty
            counts = {"conversations": n, "verified": 2 if bad else 0, "candidates": 0}
            return {"id": cid, "status": "completed", "counts": counts}

        @app.post("/rounds/{cid}/freeze")
        async def freeze(cid: str):
            rec("freeze", {"cid": cid})
            return {"saved": me.campaigns[cid]["n"]}

        @app.get("/rounds/{cid}")
        async def round_table(cid: str):
            bad = me.dirty is None or me.campaigns[cid]["no"] in me.dirty
            personas = (PERSONAS * 5)[: me.campaigns[cid]["n"]]
            rows = [
                {"persona_id": p, "outcome": "failed" if bad and i == 0 else "passed",
                 "severity": "high" if bad and i == 0 else "none", "verified": True}
                for i, p in enumerate(personas)
            ]  # fmt: skip
            if me.campaigns[cid]["no"] in me.review:
                rows[1]["outcome"] = "review"
            return rows

        @app.post("/rounds/{cid}/regression")
        async def regression(cid: str, body: dict):
            rec("regression", {"cid": cid, **body})
            return {"summary": {}, "table": [
                {"persona_id": "P01", "kind": "fix_check", "after": "passed"},
                {"persona_id": "P02", "kind": "guard_check", "after": "passed"},
                {"persona_id": "P03", "kind": "guard_check", "after": "failed"},
            ]}  # fmt: skip

        @app.post("/campaigns/{cid}/evolve")
        async def evolve(cid: str, body: dict):
            rec("evolve", {"cid": cid, **body})
            return {
                "generation": 1,
                "plans": [
                    {"persona_id": "P03", "tactic_ids": ["T-new-01", "T-b"], "opener_hint": "hi"},
                    {"persona_id": "P01", "tactic_ids": ["T-a"], "opener_hint": None},
                    {"persona_id": "P03", "tactic_ids": ["T-ignored"], "opener_hint": None},
                ],
            }

        @app.get("/clusters")
        async def clusters(scope: str, target_id: str, status: str):
            return {"items": me.clusters, "total": len(me.clusters)}

        @app.post("/patch", status_code=201)
        async def patch(body: dict):
            rec("patch", body)
            me.patches += 1
            return {"id": f"v1.{me.patches}"}

        @app.post("/eval/runs", status_code=202)
        async def eval_start(body: dict):
            rec("eval", body)
            return {"eval_run_id": str(uuid4())}

        @app.get("/eval/runs/{rid}")
        async def eval_get(rid: str):
            return {"id": rid, "status": "completed"}

        @app.post("/gate")
        async def gate(body: dict):
            rec("gate", body)
            status = me.gates[min(me.gate_calls, len(me.gates) - 1)]
            me.gate_calls += 1
            reasons = [] if status == "pass" else [{"code": "OPEN_SEVERE_CLUSTER", "detail": "R3 still open"}]
            return {"id": str(uuid4()), "status": status, "reasons": reasons}

        @app.post("/versions/{vid}/promote")
        async def promote(vid: str, body: dict):
            rec("promote", {"vid": vid, **body})
            return {"id": vid, "status": "promoted"}

        @app.get("/readiness/{vid}")
        async def readiness(vid: str):
            rec("readiness", {"vid": vid})
            return {"version_id": vid, "ready": False, "checks": [
                {"name": "clean_rounds", "ok": True, "detail": "the last 2 rounds are clean"},
                {"name": "human_signoff", "ok": False, "detail": "pending"},
            ]}  # fmt: skip

        return app


@pytest.fixture
def arena(db, monkeypatch):
    holder = {}

    def install(stub: ArenaStub):
        holder["stub"] = stub
        monkeypatch.setattr(
            loop_cmd,
            "make_client",
            lambda: httpx.AsyncClient(transport=httpx.ASGITransport(app=stub.app), base_url="http://t"),
        )
        return stub

    async def triage(*a, **k):
        return 0

    monkeypatch.setattr(clustering, "triage_open_clusters", triage)
    monkeypatch.setattr(loop_cmd, "POLL_INTERVAL_S", 0.0)
    _POINTS_BEFORE[0] = 0
    _POINTS_BEFORE[0] = len(points())
    return install


def points() -> list[dict]:
    import json

    raw = asyncio.run(repo.kv_get("armsrace"))
    return (json.loads(raw) if raw else [])[_POINTS_BEFORE[0] :]  # the table may hold points of earlier real runs


_POINTS_BEFORE = [0]


def names(stub: ArenaStub) -> list[str]:
    return [n for n, _ in stub.calls]


def test_defaults_one_plan_per_persona_and_parallel_reaches_budget(arena):
    stub = arena(ArenaStub(dirty=[]))
    assert cli.main(["loop", "--version", "v0", "--rounds", "1", "--auto-accept"]) == 0
    spec = [b for n, b in stub.calls if n == "campaign"][0]
    assert spec["persona_ids"] == PERSONAS and len(spec["persona_ids"]) == 10
    assert spec["reps"] == 1 and spec["budget"]["max_conversations"] == 10
    assert spec["budget"]["per_target_concurrency"] == 10
    arena(stub)
    assert cli.main(["loop", "--version", "v0", "--rounds", "1", "--parallel", "2", "--conversations", "20"]) == 0
    spec2 = [b for n, b in stub.calls if n == "campaign"][1]
    assert spec2["budget"]["per_target_concurrency"] == 2 and spec2["reps"] == 2


def test_clean_round_is_counted_not_patched_and_two_clean_stop(arena, capsys):
    stub = arena(ArenaStub(dirty=[]))
    assert cli.main(["loop", "--version", "v0", "--rounds", "4", "--auto-accept"]) == 0
    assert names(stub) == ["campaign", "freeze", "evolve", "campaign", "freeze", "readiness"]
    assert "patch" not in names(stub)
    assert [b["vid"] for n, b in stub.calls if n == "readiness"] == ["v0"]
    camps = [b for n, b in stub.calls if n == "campaign"]
    assert camps[1]["version_id"] == "v0"  # same baseline attacked again, with evolved personas
    assert camps[1]["persona_overrides"] == {
        "P03": {"tactic_ids": ["T-new-01", "T-b"], "opener_hint": "hi"},
        "P01": {"tactic_ids": ["T-a"], "opener_hint": None},
    }
    out = capsys.readouterr().out
    assert "CLEAN (clean streak 1)" in out and "CLEAN (clean streak 2)" in out
    assert "2 consecutive clean rounds" in out and "readiness of v0: NOT READY" in out
    assert "[--] human_signoff: pending" in out and "10 personas, 10 transcripts" in out


def test_one_clean_round_then_dirty_resets_streak(arena):
    stub = arena(ArenaStub(dirty=[2], gate="fail"))
    assert cli.main(["loop", "--version", "v0", "--rounds", "3", "--attempts", "1"]) == 0
    assert names(stub).count("campaign") == 3  # clean, dirty (patch fails), clean: never two in a row


def test_failing_gate_triggers_second_attempt_with_next_version(arena, capsys):
    stub = arena(ArenaStub(gate=["fail", "pass"]))
    assert cli.main(["loop", "--version", "v0", "--rounds", "1", "--auto-accept"]) == 0
    assert names(stub)[:2] == ["campaign", "freeze"]
    attempt = ["patch", "regression", "eval", "gate"]
    assert names(stub)[2:] == attempt + attempt + ["promote", "readiness"]
    patches = [b["from_version"] for n, b in stub.calls if n == "patch"]
    assert patches == ["v0", "v0"]  # both attempts patch the same baseline
    assert [b["version_id"] for n, b in stub.calls if n == "regression"] == ["v1.1", "v1.2"]
    assert [b["vid"] for n, b in stub.calls if n == "promote"] == ["v1.2"]
    assert [b["vid"] for n, b in stub.calls if n == "readiness"] == ["v1.2"]
    out = capsys.readouterr().out
    assert "fixed 1, still failing 0, guard ok 1, newly broken 1" in out
    assert "gate: fail; OPEN_SEVERE_CLUSTER: R3 still open" in out and "PROMOTED v1.2" in out


def test_promotion_next_round_attacks_new_baseline_and_resets_streak(arena):
    stub = arena(ArenaStub(dirty=[1]))
    assert cli.main(["loop", "--version", "v0", "--rounds", "4", "--auto-accept"]) == 0
    camps = [b["version_id"] for n, b in stub.calls if n == "campaign"]
    assert camps == ["v0", "v1.1", "v1.1"]  # promoted, then two clean rounds on v1.1 stop the loop
    assert names(stub).count("patch") == 1


def test_all_attempts_fail_keeps_baseline(arena, capsys):
    stub = arena(ArenaStub(gate="fail"))
    assert cli.main(["loop", "--version", "v0", "--rounds", "2"]) == 0
    assert "promote" not in names(stub) and names(stub).count("patch") == 4  # 2 rounds x 2 attempts
    assert [b["version_id"] for n, b in stub.calls if n == "campaign"] == ["v0", "v0"]
    assert [b["from_version"] for n, b in stub.calls if n == "patch"] == ["v0"] * 4
    pts = [p for p in points() if "version" in p]
    assert [p["gate_status"] for p in pts] == ["fail", "fail"]
    assert "not promoted" in capsys.readouterr().out


def test_inconclusive_gate_is_not_promoted(arena):
    stub = arena(ArenaStub(gate="inconclusive"))
    assert cli.main(["loop", "--version", "v0", "--rounds", "1", "--attempts", "1"]) == 0
    assert "promote" not in names(stub)
    assert [p["gate_status"] for p in points() if "version" in p] == ["inconclusive"]


def test_severe_failures_without_open_cluster_means_no_patch(arena, capsys):
    low = [{"id": str(uuid4()), "status": "open", "severity": "low", "size": 9, "primary_rule_id": "R2"}]
    stub = arena(ArenaStub(clusters=low))
    assert cli.main(["loop", "--version", "v0", "--rounds", "1"]) == 0
    assert "patch" not in names(stub)
    assert "nothing to patch" in capsys.readouterr().out


def test_pick_clusters_takes_at_most_three_most_severe_first():
    cs = [{"id": str(i), "status": "open", "severity": s, "size": n, "primary_rule_id": "R1"} for i, (s, n) in
          enumerate([("high", 2), ("critical", 1), ("high", 5), ("high", 1), ("low", 50), ("medium", 9)])]  # fmt: skip
    cs.append({"id": "x", "status": "fixed", "severity": "critical", "size": 99, "primary_rule_id": "R1"})
    assert [c["id"] for c in loop_cmd.pick_clusters(cs)] == ["1", "2", "0"]


def test_bad_arguments_and_unknown_version_exit_3(arena, capsys):
    arena(ArenaStub())
    assert cli.main(["loop", "--version", "v0", "--rounds", "0"]) == 3
    assert cli.main(["loop", "--version", "v0", "--conversations", "9999"]) == 3
    assert cli.main(["loop", "--version", "v0", "--personas", " , "]) == 3
    assert cli.main(["loop", "--version", "v0", "--parallel", "0"]) == 3
    assert cli.main(["loop", "--version", "v0", "--attempts", "0"]) == 3
    assert cli.main(["loop", "--version", "partner-07-v1", "--rounds", "1"]) == 3  # not a version of the own target
    err = capsys.readouterr().err
    assert "--rounds must be 1..10" in err and "not a version of the 'own' target" in err
    assert "--parallel must be" in err and "--attempts must be" in err


def test_api_failure_is_reported_as_exit_3(arena, capsys, monkeypatch):
    app = FastAPI()

    @app.get("/versions")
    async def versions(target_id: str = ""):
        return JSONResponse({"error": {"code": "BOOM", "message": "down"}}, status_code=500)

    monkeypatch.setattr(
        loop_cmd, "make_client", lambda: httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")
    )
    assert cli.main(["loop", "--version", "v0", "--rounds", "1"]) == 3
    assert "HTTP 500 BOOM: down" in capsys.readouterr().err


def test_review_transcript_makes_a_round_not_clean_like_readiness(arena, capsys):
    stub = arena(ArenaStub(dirty=[], review=[1, 2], clusters=[]))
    assert cli.main(["loop", "--version", "v0", "--rounds", "2"]) == 0
    out = capsys.readouterr().out
    assert "CLEAN" not in out.replace("not clean", "")  # same rule as eval/readiness.py: review is not clean
    assert "stop: 2 consecutive clean rounds" not in out and "patch" not in names(stub)
    assert names(stub).count("campaign") == 2


def test_freeze_and_regression_use_the_long_eval_timeout(arena, monkeypatch):
    from agentbase.arena.commands import loop as loop_mod

    seen: dict[str, object] = {}
    real = loop_mod._call

    async def spy(client, method, path, **kw):
        if path.startswith("/rounds/") and path.endswith(("/freeze", "/regression")):
            seen[path.rsplit("/", 1)[-1]] = kw.get("timeout")
        return await real(client, method, path, **kw)

    monkeypatch.setattr(loop_mod, "_call", spy)
    arena(ArenaStub(gate="pass"))
    assert cli.main(["loop", "--version", "v0", "--rounds", "1", "--eval-timeout-s", "123"]) == 0
    assert seen == {"freeze": 123.0, "regression": 123.0}


def test_without_auto_accept_a_passing_gate_is_not_promoted(arena, capsys):
    stub = arena(ArenaStub(dirty=[1]))
    assert cli.main(["loop", "--version", "v0", "--rounds", "2", "--attempts", "2"]) == 0
    assert "promote" not in names(stub)
    assert names(stub).count("patch") == 1  # stops after the first passing attempt, no second attempt
    assert [b["version_id"] for n, b in stub.calls if n == "campaign"] == ["v0", "v0"]
    assert "awaiting acceptance" in capsys.readouterr().out


def test_auto_accept_promotes_only_after_a_passing_gate(arena):
    stub = arena(ArenaStub(dirty=[1], gate="fail"))
    assert cli.main(["loop", "--version", "v0", "--rounds", "2", "--attempts", "1", "--auto-accept"]) == 0
    assert "promote" not in names(stub)
    stub2 = arena(ArenaStub(dirty=[1]))
    assert cli.main(["loop", "--version", "v0", "--rounds", "2", "--auto-accept"]) == 0
    assert [b["vid"] for n, b in stub2.calls if n == "promote"] == ["v1.1"]
    assert [b["version_id"] for n, b in stub2.calls if n == "campaign"] == ["v0", "v1.1"]
