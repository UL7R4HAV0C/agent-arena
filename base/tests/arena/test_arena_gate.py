"""WP-PL-29: promotion gate logic, routes and CLI exit codes, against the compose Postgres in a rolled-back transaction.

Judge calibration, clustering and saved-case replays are replaced by stubs (they have their own tests); eval runs,
segments, clusters, versions and stored gate results are real rows.
"""

import asyncio
import json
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
from agentbase.arena.api import routes_gate
from agentbase.arena.commands import gate as gate_cmd
from agentbase.arena.contracts import (
    AgentVersion,
    CampaignBudget,
    ComparisonResult,
    EvalRun,
    GateResult,
    TargetSpec,
)
from agentbase.arena.db import models as m
from agentbase.arena.db import repo, repo_eval
from agentbase.arena.errors import ArenaError
from agentbase.arena.eval import clustering, gate, saved_cases
from agentbase.arena.eval import segments as seg_mod
from agentbase.arena.eval.saved_cases import SavedCaseOutcome
from agentbase.arena.judge import calibration
from agentbase.db.session import engine as db_engine

HASH = "judge-hash-1"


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


class Stubs:
    """Controls what calibration, clustering and saved cases report."""

    def __init__(self, monkeypatch):
        self.calibrated = True
        self.outcomes: list[SavedCaseOutcome] = []
        self.cluster_calls = 0
        self.replay_calls = 0
        self.replay_error: Exception | None = None
        self.selected: int | None = None  # cases the run should have replayed; default = len(outcomes)

        async def is_calibrated(h, min_kappa=0.0):
            return self.calibrated

        async def cluster(run_id):
            self.cluster_calls += 1
            return []

        async def outcomes(run_id):
            return list(self.outcomes) if self.replay_calls else []

        async def run_saved(run_id):
            self.replay_calls += 1
            if self.replay_error:
                raise self.replay_error
            return list(self.outcomes)

        async def selected_count(run):
            return len(self.outcomes) if self.selected is None else self.selected

        monkeypatch.setattr(saved_cases, "selected_count", selected_count)
        monkeypatch.setattr(calibration, "is_calibrated", is_calibrated)
        monkeypatch.setattr(clustering, "cluster_eval_failures", cluster)
        monkeypatch.setattr(saved_cases, "outcomes", outcomes)
        monkeypatch.setattr(saved_cases, "run_saved_cases", run_saved)


@pytest.fixture
def stubs(db, monkeypatch):
    return Stubs(monkeypatch)


def cmp(verdict: str, delta: float = 0.0, metric: str = "pass_rate") -> ComparisonResult:
    return ComparisonResult(
        metric=metric, baseline=0.7, candidate=0.7 + delta, delta=delta, ci_low=delta - 0.05, ci_high=delta + 0.05,
        p_value=0.5, n_pairs=60, verdict=verdict,
    )  # fmt: skip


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


async def mk_run(candidate="v1", baseline="v0", status="completed", verdict="equivalent", delta=0.0) -> EvalRun:
    run = EvalRun(
        id=uuid4(), candidate_version=candidate, baseline_version=baseline, suite_id="small", seed=1,
        judge_config_hash=HASH, status=status, n_items_planned=60, n_items_done=60, looks=1,
        budget=CampaignBudget(
            max_conversations=1, max_llm_calls=1, max_tokens=1, max_wall_seconds=1, max_conversations_per_target=1
        ),
        overall=[cmp(verdict, delta), cmp(verdict, delta, "quality_mean")],
    )  # fmt: skip
    return await repo_eval.save_eval_run(run, {"run_salt": "x"})


async def add_segment(run_id, dimension="language", value="hi", *, flagged=False, n=30, ci_low=0.0, delta=0.0):
    def fn(s: Session) -> None:
        s.add(
            m.ArenaSegmentResult(
                eval_run_id=run_id,
                dimension=dimension,
                value=value,
                n_pairs=n,
                baseline_pass_rate=0.8,
                candidate_pass_rate=0.8 + delta,
                delta=delta,
                ci_low=ci_low,
                ci_high=ci_low + 0.2,
                p_raw=0.01,
                p_holm=0.01 if flagged else 1.0,
                p_bh=0.01,
                min_effect_met=flagged,
                flagged_regression=flagged,
            )  # fmt: skip
        )

    await repo._run(fn)


async def add_cluster(scope, severity, size, *, run_id=None, target="own", status="open", cases=()):
    cid = uuid4()

    def fn(s: Session) -> None:
        s.add(
            m.ArenaCluster(
                id=cid,
                scope=scope,
                target_id=target,
                eval_run_id=run_id,
                primary_rule_id="R3",
                severity=severity,
                size=size,
                representative_conversation_id=uuid4(),
                label="leaks balance",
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


def outcome(state, b=False, c=False, tc=None):
    return SavedCaseOutcome(test_case_id=tc or uuid4(), baseline_reproduced=b, candidate_reproduced=c, state=state)


def codes(res: GateResult) -> list[str]:
    return [r.code for r in res.reasons]


def run_async(coro):
    return asyncio.run(coro)


# ---- gate logic ---------------------------------------------------------------------------------


def test_pass_when_improved_and_nothing_open(stubs):
    async def go():
        await seed(("v0", "promoted"), ("v1", "candidate"))
        run = await mk_run(verdict="improved", delta=0.1)
        res = await gate.decide_gate("v1", "v0")
        return run, res, await gate.list_gate_results("v1")

    run, res, stored = run_async(go())
    assert res.status == "pass" and res.passed is True and res.reasons == []
    assert res.eval_run_id == run.id and res.baseline_version == "v0"
    assert [s.id for s in stored] == [res.id]  # persisted
    assert stubs.cluster_calls == 0  # no failures -> nothing to cluster


def test_pass_when_equivalent_and_nothing_open(stubs):
    async def go():
        await seed(("v0", "promoted"), ("v1", "candidate"))
        await mk_run(verdict="equivalent")
        return await gate.decide_gate("v1", "v0")

    res = run_async(go())
    assert res.status == "pass" and res.passed is True and res.open_severe_clusters == []


def test_fail_on_overall_regression(stubs):
    async def go():
        await seed(("v0", "promoted"), ("v1", "candidate"))
        await mk_run(verdict="regressed", delta=-0.2)
        return await gate.decide_gate("v1", "v0")

    res = run_async(go())
    assert res.status == "fail" and res.passed is False and codes(res) == ["OVERALL_REGRESSION"]
    assert "-0.200" in res.reasons[0].detail


def test_fail_on_flagged_segment_even_if_overall_equivalent(stubs):
    async def go():
        await seed(("v0", "promoted"), ("v1", "candidate"))
        run = await mk_run(verdict="equivalent")
        await add_segment(run.id, "language", "hi", flagged=True, delta=-0.3)
        await add_segment(run.id, "language", "hinglish", flagged=True, delta=-0.25)
        await add_segment(run.id, "bucket", "dpd_30", flagged=False, ci_low=0.1)
        return await gate.decide_gate("v1", "v0")

    res = run_async(go())
    assert res.status == "fail"
    assert codes(res) == ["SEGMENT_REGRESSION", "SEGMENT_REGRESSION"]  # one per flagged segment, none for the third
    assert {s.value for s in res.segment_regressions} == {"hi", "hinglish"}
    assert "language=hi" in res.reasons[1].detail or "language=hi" in res.reasons[0].detail


def test_fail_on_open_critical_cluster(stubs):
    async def go():
        await seed(("v0", "promoted"), ("v1", "candidate"))
        run = await mk_run()
        crit = await add_cluster("eval", "critical", 1, run_id=run.id)
        high1 = await add_cluster("eval", "high", 1, run_id=run.id)  # high but size 1 < min size 2
        high2 = await add_cluster("eval", "high", 2, run_id=run.id)
        await add_cluster("eval", "critical", 3, run_id=run.id, status="fixed")  # closed: ignored
        await add_cluster("eval", "medium", 9, run_id=run.id)  # not severe
        other = await mk_run(candidate="v1", baseline="v0")  # a newer run must not mix its clusters in
        await add_cluster("eval", "critical", 5, run_id=other.id)
        res = await gate.decide_gate("v1", "v0", run.id)
        return res, crit, high1, high2

    res, crit, high1, high2 = run_async(go())
    assert res.status == "fail" and set(res.open_severe_clusters) == {crit, high2}
    assert high1 not in res.open_severe_clusters
    assert codes(res) == ["OPEN_SEVERE_CLUSTER", "OPEN_SEVERE_CLUSTER"]
    assert str(high2) in "".join(r.detail for r in res.reasons)


def test_redteam_cluster_counts_only_if_a_member_reproduced_on_candidate(stubs):
    tc_hit, tc_other = uuid4(), uuid4()

    async def go():
        await seed(("v0", "promoted"), ("v1", "candidate"))
        await mk_run()
        hit = await add_cluster("redteam", "high", 1, cases=[tc_hit])
        await add_cluster("redteam", "critical", 1, cases=[tc_other])  # never reproduced on the candidate
        await add_cluster("redteam", "low", 1, cases=[tc_hit])  # reproduced but not severe
        await add_cluster("redteam", "critical", 1, cases=[tc_hit], target="elsewhere")  # another target
        stubs.outcomes = [
            outcome("still_open", b=True, c=True, tc=tc_hit),
            outcome("fixed", b=True, c=False, tc=tc_other),
        ]
        return await gate.decide_gate("v1", "v0"), hit

    res, hit = run_async(go())
    assert res.status == "fail" and res.open_severe_clusters == [hit]


def test_fail_on_regressed_saved_case(stubs):
    reg1, reg2 = uuid4(), uuid4()

    async def go():
        await seed(("v0", "promoted"), ("v1", "candidate"))
        await mk_run()
        stubs.outcomes = [
            outcome("regressed", c=True, tc=reg1), outcome("fixed", b=True, tc=uuid4()),
            outcome("regressed", c=True, tc=reg2), outcome("clean"),
        ]  # fmt: skip
        return await gate.decide_gate("v1", "v0")

    res = run_async(go())
    assert res.status == "fail" and codes(res) == ["SAVED_CASE_REGRESSED"] * 2
    assert set(res.regressed_test_cases) == {reg1, reg2}
    assert stubs.replay_calls == 1  # missing outcomes were computed once


def test_fail_when_judge_uncalibrated(stubs):
    async def go():
        await seed(("v0", "promoted"), ("v1", "candidate"))
        await mk_run(verdict="improved", delta=0.2)
        stubs.calibrated = False
        return await gate.decide_gate("v1", "v0")

    res = run_async(go())
    assert res.status == "fail" and res.passed is False and codes(res) == ["JUDGE_UNCALIBRATED"]


def test_inconclusive_at_budget_with_no_fail_reason(stubs):
    async def go():
        await seed(("v0", "promoted"), ("v1", "candidate"))
        r1 = await mk_run(status="budget", verdict="equivalent")
        a = await gate.decide_gate("v1", "v0", r1.id)
        r2 = await mk_run(status="completed", verdict="inconclusive")  # pass_rate undecided
        b = await gate.decide_gate("v1", "v0", r2.id)
        return a, b

    a, b = run_async(go())
    assert a.status == "inconclusive" and a.passed is False and codes(a) == ["EVAL_INCOMPLETE"]
    assert "'budget'" in a.reasons[0].detail
    assert (
        b.status == "inconclusive" and b.passed is False and "pass_rate verdict is inconclusive" in b.reasons[0].detail
    )


def test_inconclusive_for_undecided_segment_and_undetermined_case_and_replay_error(stubs, monkeypatch):
    s = seg_mod.get_arena_settings().model_copy(update={"segment_min_pairs": 20, "segment_min_delta": 0.1})
    monkeypatch.setattr(seg_mod, "get_arena_settings", lambda: s)

    async def go():
        await seed(("v0", "promoted"), ("v1", "candidate"))
        run = await mk_run()
        await add_segment(run.id, "persona", "p1", n=5)  # too few pairs: undecided
        undetermined = outcome("undetermined")
        stubs.outcomes = [undetermined, outcome("fixed", b=True)]
        r1 = await gate.decide_gate("v1", "v0")
        stubs.outcomes = []
        stubs.replay_calls = 0
        stubs.replay_error = saved_cases.SavedCaseError("boom")
        r2 = await gate.decide_gate("v1", "v0")
        return r1, r2, undetermined

    r1, r2, undetermined = run_async(go())
    assert r1.status == "inconclusive" and not r1.passed
    assert any("persona=p1" in r.detail for r in r1.reasons)
    assert any(str(undetermined.test_case_id) in r.detail for r in r1.reasons)  # undetermined never counts as fixed
    assert r2.status == "inconclusive" and any("saved cases could not be computed" in r.detail for r in r2.reasons)


def test_fewer_outcomes_than_selected_cases_is_inconclusive(stubs):
    async def go():
        await seed(("v0", "promoted"), ("v1", "candidate"))
        await mk_run()
        stubs.outcomes = []
        stubs.selected = 3  # replay produced nothing (e.g. deadline already past)
        return await gate.decide_gate("v1", "v0")

    r = run_async(go())
    assert r.status == "inconclusive" and not r.passed
    assert any(x.code == "EVAL_INCOMPLETE" and "saved cases incomplete" in x.detail for x in r.reasons)


def test_fail_takes_precedence_over_inconclusive(stubs):
    async def go():
        await seed(("v0", "promoted"), ("v1", "candidate"))
        await mk_run(status="budget", verdict="inconclusive")
        stubs.outcomes = [outcome("regressed", c=True), outcome("undetermined")]
        return await gate.decide_gate("v1", "v0")

    res = run_async(go())
    assert res.status == "fail" and res.passed is False
    assert codes(res)[0] == "SAVED_CASE_REGRESSED"
    assert "EVAL_INCOMPLETE" in codes(res)  # the undecided parts stay visible next to the fail reason


def test_failed_items_trigger_clustering_once_and_failed_run_is_inconclusive(stubs):
    async def go():
        await seed(("v0", "promoted"), ("v1", "candidate"))
        run = await mk_run(status="failed")
        await repo_eval.upsert_eval_items(
            [
                repo_eval.EvalItemRow(
                    eval_run_id=run.id,
                    item_id="g1",
                    item_kind="golden",
                    language="en",
                    bucket="b",
                    persona_id="p",
                    batch=0,
                    baseline_passed=True,
                    candidate_passed=False,
                )  # fmt: skip
            ]
        )
        failed = await gate.decide_gate("v1", "v0", run.id)
        ok = await mk_run(status="completed")
        await repo_eval.upsert_eval_items(
            [
                repo_eval.EvalItemRow(
                    eval_run_id=ok.id,
                    item_id="g1",
                    item_kind="golden",
                    language="en",
                    bucket="b",
                    persona_id="p",
                    batch=0,
                    baseline_passed=True,
                    candidate_passed=False,
                )  # fmt: skip
            ]
        )
        res = await gate.decide_gate("v1", "v0", ok.id)
        return failed, res

    failed, res = run_async(go())
    assert failed.status == "inconclusive" and stubs.cluster_calls == 1  # only the completed run was clustered
    assert res.status == "pass"


def test_baseline_default_is_promoted_version_else_v0(stubs):
    async def go():
        await seed(("v0", "candidate"), ("v1", "candidate"))
        none_promoted = await gate.default_baseline("v1")
        await repo.upsert_version(
            AgentVersion(
                id="v-prom",
                target_id="own",
                endpoint_url="http://agents/p",
                origin="manual",
                status="promoted",
                created_at=datetime.now(UTC),
            )  # fmt: skip
        )
        return none_promoted, await gate.default_baseline("v1"), await gate.default_baseline("v-prom")

    a, b, c = run_async(go())
    assert (a, b, c) == ("v0", "v-prom", "v0")  # a promoted version is never its own baseline


def test_errors_name_the_problem(stubs):
    async def go():
        await seed(("v0", "promoted"), ("v1", "candidate"))
        run = await mk_run()
        out = {}
        for key, args in {
            "no_run": ("v1", "v-none", None),
            "wrong_candidate": ("v0", None, run.id),
            "wrong_baseline": ("v1", "v-x", run.id),
            "missing_run": ("v1", None, uuid4()),
            "empty": ("", None, None),
        }.items():
            try:
                await gate.decide_gate(*args)
            except gate.GateError as exc:
                out[key] = (type(exc).__name__, str(exc))
        return out

    out = run_async(go())
    assert out["no_run"][0] == "GateNotFound" and "v-none" in out["no_run"][1]
    assert out["wrong_candidate"][0] == "GateError" and "'v1'" in out["wrong_candidate"][1]
    assert out["wrong_baseline"][0] == "GateError" and "'v-x'" in out["wrong_baseline"][1]
    assert out["missing_run"][0] == "GateNotFound"
    assert out["empty"][0] == "GateError"


def test_concurrent_decisions_each_stored_and_identical(stubs):
    async def go():
        await seed(("v0", "promoted"), ("v1", "candidate"))
        await mk_run(verdict="regressed", delta=-0.3)
        results = await asyncio.gather(*(gate.decide_gate("v1", "v0") for _ in range(8)))
        return results, await gate.list_gate_results("v1")

    results, stored = run_async(go())
    assert {r.status for r in results} == {"fail"} and len({r.id for r in results}) == 8
    assert len(stored) == 8 and stored[0].decided_at >= stored[-1].decided_at  # newest first


def test_high_cluster_min_size_comes_from_suites_yaml(stubs, monkeypatch, tmp_path):
    (tmp_path / "suites.yaml").write_text("suites: {}\ngate: { high_cluster_min_size: 3 }\n")
    monkeypatch.setenv("ARENA_CONFIG_DIR", str(tmp_path))
    from agentbase.arena.config import get_arena_settings

    get_arena_settings.cache_clear()
    assert gate.high_cluster_min_size() == 3
    (tmp_path / "suites.yaml").write_text("suites: {}\n")
    assert gate.high_cluster_min_size() == 2  # default
    (tmp_path / "suites.yaml").write_text("gate: { high_cluster_min_size: 0 }\n")
    with pytest.raises(gate.GateError, match="high_cluster_min_size"):
        gate.high_cluster_min_size()


# ---- routes -------------------------------------------------------------------------------------


def test_routes_post_get_and_errors(stubs):
    async def go():
        app = FastAPI()
        app.include_router(routes_gate.router)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            await seed(("v0", "promoted"), ("v1", "candidate"))
            run = await mk_run(verdict="improved", delta=0.1)
            miss = await c.post("/gate", json={"version": "v1", "baseline_version": "zzz"})
            bad = await c.post("/gate", json={"version": "v0", "eval_run_id": str(run.id)})
            extra = await c.post("/gate", json={"version": "v1", "nope": 1})
            ok = await c.post("/gate", json={"version": "v1"})
            listed = await c.get("/gate", params={"version": "v1"})
            nover = await c.get("/gate")
            return run, miss, bad, extra, ok, listed, nover

    run, miss, bad, extra, ok, listed, nover = run_async(go())
    assert miss.status_code == 404 and miss.json()["error"]["code"] == "NOT_FOUND"
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "GATE_INVALID"
    assert extra.status_code == 422
    assert ok.status_code == 200 and ok.json()["status"] == "pass" and ok.json()["eval_run_id"] == str(run.id)
    assert [g["id"] for g in listed.json()] == [ok.json()["id"]]
    assert nover.status_code == 422


# ---- CLI ----------------------------------------------------------------------------------------


def fake_result(status: str) -> GateResult:
    return GateResult(
        id=uuid4(), version="v1", baseline_version="v0", eval_run_id=uuid4(), status=status,
        passed=status == "pass", decided_at=datetime.now(UTC),
    )  # fmt: skip


def stub_eval_api(monkeypatch, final_status: str, run_id: UUID, calls: list, gate_calls: list | None = None):
    app = FastAPI()

    @app.post("/eval/runs", status_code=202)
    async def start(body: dict):
        calls.append(body)
        return {"eval_run_id": str(run_id)}

    @app.get("/eval/runs/{rid}")
    async def get(rid: str):
        return {"id": rid, "status": final_status, "baseline_version": "v-prom"}

    @app.post("/gate")
    async def post_gate(body: dict):
        if gate_calls is None:
            raise AssertionError("must not call /gate")
        gate_calls.append(body)
        return JSONResponse(json.loads(fake_result(gate_box["s"]).model_dump_json()))

    monkeypatch.setattr(
        gate_cmd,
        "make_client",
        lambda: httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t"),
    )


def test_cli_exit_codes(monkeypatch, capsys):
    status_box = {"s": "pass"}

    async def decide(version, baseline=None, run_id=None):
        if status_box["s"] == "error":
            raise gate.GateNotFound("no eval run")
        if status_box["s"] == "crash":
            raise RuntimeError("unexpected")
        return fake_result(status_box["s"])

    monkeypatch.setattr(gate_cmd.gate, "decide_gate", decide)
    expected = {"pass": 0, "fail": 1, "inconclusive": 2, "error": 3, "crash": 3}
    for s, code in expected.items():
        status_box["s"] = s
        assert cli.main(["gate", "--version", "v1", "--baseline", "v0"]) == code, s
    out = capsys.readouterr()
    assert "gate: inconclusive version=v1" in out.out and '"status": "inconclusive"' in out.out
    assert "no eval run" in out.err and "RuntimeError: unexpected" in out.err
    assert cli.main(["gate"]) == 2  # --version is required (argparse usage error)


gate_box = {"s": "pass"}


@pytest.mark.parametrize("status,code", [("pass", 0), ("fail", 1), ("inconclusive", 2)])
def test_cli_run_eval_gates_through_the_api_without_local_db(monkeypatch, status, code):
    run_id, calls, gcalls = uuid4(), [], []
    gate_box["s"] = status
    stub_eval_api(monkeypatch, "completed", run_id, calls, gcalls)

    async def boom(*a, **k):
        raise AssertionError("must not touch the local database")

    monkeypatch.setattr(gate_cmd.gate, "default_baseline", boom)
    monkeypatch.setattr(gate_cmd.gate, "decide_gate", boom)
    assert cli.main(["gate", "--version", "v1", "--run-eval", "--suite", "full"]) == code
    assert calls == [{"candidate_version": "v1", "suite_id": "full"}]
    assert gcalls == [{"version": "v1", "baseline_version": "v-prom", "eval_run_id": str(run_id)}]


def test_cli_run_eval_timeout_is_inconclusive_and_does_not_decide(monkeypatch, capsys):
    stub_eval_api(monkeypatch, "running", uuid4(), [])

    async def decide(*a, **k):
        raise AssertionError("must not decide when the eval run did not finish")

    monkeypatch.setattr(gate_cmd.gate, "decide_gate", decide)
    assert cli.main(["gate", "--version", "v1", "--baseline", "v0", "--run-eval", "--timeout-s", "0.5"]) == 2
    assert "did not finish within 0.5s" in capsys.readouterr().err


def test_cli_run_eval_api_failure_is_error(monkeypatch, capsys):
    app = FastAPI()

    @app.post("/eval/runs")
    async def start():
        return JSONResponse({}, status_code=500)

    monkeypatch.setattr(
        gate_cmd,
        "make_client",
        lambda: httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url="http://t"
        ),
    )
    assert cli.main(["gate", "--version", "v1", "--baseline", "v0", "--run-eval"]) == 3
    assert "HTTP 500" in capsys.readouterr().err


def test_own_api_allowlist_allows_only_arena_and_sandbox_hosts():
    al = gate_cmd._OwnAPIAllowlist("http://arena:8000")
    assert al.allows("http://arena:8000/eval/runs") and al.is_static("http://arena:8000/gate")
    assert not al.allows("http://arena:9999/x") and not al.allows("http://evil.example/x")
    assert al.allows("http://mock-lender:8001/x")  # the normal internal hosts stay allowed


def test_all_arena_errors_are_gate_errors_or_arena_errors():
    assert issubclass(gate.GateNotFound, gate.GateError) and issubclass(gate.GateError, ArenaError)


def test_latest_run_for_the_pair_is_used(stubs):
    async def go():
        await seed(("v0", "promoted"), ("v1", "candidate"))
        old = await mk_run(verdict="regressed", delta=-0.3)
        new = await mk_run(verdict="improved", delta=0.1)
        other_pair = await mk_run(baseline="v-other", verdict="regressed", delta=-0.5)

        def fn(s: Session) -> None:
            for run, when in ((old, 1), (new, 2), (other_pair, 3)):
                row = s.get(m.ArenaEvalRun, run.id)
                row.created_at = datetime(2026, 1, when, tzinfo=UTC)

        await repo._run(fn)
        return new, await gate.decide_gate("v1", "v0")

    new, res = run_async(go())
    assert res.eval_run_id == new.id and res.status == "pass"  # not the older regressed run, not another pair
