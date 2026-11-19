"""WP-PL-22: eval run, report and ranking routes, against the compose Postgres in a rolled-back transaction.

Runs are driven in-process through httpx's ASGI transport on ONE event loop, so the background tasks started by
the routes live as long as the test body. LLM mode is fake; the conversation target is a stub adapter.
"""

import asyncio
import json
import threading
import zlib
from datetime import UTC, datetime

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import delete, inspect
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from agentbase.arena.adapters.base import AgentReply
from agentbase.arena.api import routes_eval
from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import AgentVersion, TargetSpec
from agentbase.arena.db import models as m
from agentbase.arena.db import repo, repo_eval
from agentbase.arena.db.repo_eval import EvalItemRow
from agentbase.arena.eval import pipeline as pl
from agentbase.arena.eval import rank as rank_mod
from agentbase.arena.eval import segments as seg_mod
from agentbase.arena.eval import sequential as seq
from agentbase.arena.eval import stats as stats_mod
from agentbase.arena.judge import calibration
from agentbase.arena.llm.budget import get_budget_guard
from agentbase.arena.runner import killswitch, pool
from agentbase.db.session import engine as db_engine


@pytest.fixture(autouse=True)
def clean_state():
    pool.reset_state()
    killswitch.reset_cache()
    routes_eval.reset_state()
    yield
    pool.reset_state()
    killswitch.reset_cache()
    routes_eval.reset_state()


@pytest.fixture
def db(monkeypatch):
    try:
        names = set(inspect(db_engine).get_table_names())
    except OperationalError:
        pytest.skip("database not reachable")
    if "arena_eval_runs" not in names:
        pytest.skip("arena migration not applied")
    conn = db_engine.connect()
    outer = conn.begin()
    lock = threading.Lock()
    conn.execute(delete(m.ArenaKV).where(m.ArenaKV.key.like("aa:%")))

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

    async def no_calibration():
        return None

    monkeypatch.setattr(calibration, "latest_holdout_report", no_calibration)
    yield conn
    outer.rollback()
    conn.close()


def tune(monkeypatch, **kw):
    s = get_arena_settings().model_copy(update=kw)
    for mod in (seq, seg_mod, stats_mod):
        monkeypatch.setattr(mod, "get_arena_settings", lambda s=s: s)
    return s


def drive(body):
    """Run `body(client)` on one event loop with the eval router mounted."""

    async def go():
        app = FastAPI()
        app.include_router(routes_eval.router)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            return await body(c)

    return asyncio.run(go())


async def seed_versions(*ids):
    await repo.upsert_target(
        TargetSpec(id="own", name="own", owner="us", base_url="http://x:9", controllable_env=False, enabled=True)
    )
    for v in ids:
        await repo.upsert_version(
            AgentVersion(
                id=v, target_id="own", endpoint_url=f"http://agents/{v}", origin="baseline",
                status="candidate", created_at=datetime.now(UTC),
            )
        )  # fmt: skip


def crc(item_id: str, mod: int) -> int:
    return zlib.crc32(item_id.encode()) % mod


# candidate outcomes per version; the baseline passes on even crc
RULES = {
    "v-hi": lambda i: True,
    "v-a": lambda i: crc(i, 4) != 0,
    "v-b": lambda i: crc(i, 4) != 1,
    "v-lo": lambda i: crc(i, 4) == 0,
}


class ScriptedBatches:
    """Replaces pipeline.run_batch: stores scripted outcomes per candidate version and records what ran."""

    def __init__(self, monkeypatch):
        self.calls: list[tuple[str, int, list[str]]] = []
        monkeypatch.setattr(pl, "run_batch", self)

    async def __call__(self, eval_run_id, items, batch_no):
        run_ = await repo_eval.get_eval_run(eval_run_id)
        self.calls.append((run_.candidate_version, run_.seed, [i.item_id for i in items]))
        rule = RULES[run_.candidate_version]
        rows = [
            EvalItemRow(
                eval_run_id=eval_run_id,
                item_id=it.item_id,
                item_kind=it.item_kind,
                language=it.language,
                bucket=it.bucket,
                persona_id=it.persona_id,
                batch=batch_no,
                baseline_passed=crc(it.item_id, 2) == 0,
                candidate_passed=rule(it.item_id),
                baseline_quality=3,
                candidate_quality=3,
            )  # fmt: skip
            for it in items
        ]
        await repo_eval.upsert_eval_items(rows)
        return []


async def poll(client, url, done, tries=400):
    for _ in range(tries):
        r = await client.get(url)
        body = r.json()
        if done(body):
            return body
        await asyncio.sleep(0.05)
    raise AssertionError(f"timed out waiting on {url}: {body}")


def test_post_run_then_get_completed(db, monkeypatch):
    tune(monkeypatch, eval_batch_size=30, eval_max_looks=1, segment_min_pairs=1)
    ScriptedBatches(monkeypatch)

    async def body(c):
        await seed_versions("v0", "v-hi")
        r = await c.post("/eval/runs", json={"candidate_version": "v-hi", "suite_id": "small", "seed": 5})
        assert r.status_code == 202
        rid = r.json()["eval_run_id"]
        run_ = await poll(c, f"/eval/runs/{rid}", lambda b: b["status"] in ("completed", "failed", "budget"))
        segs = await c.get(f"/eval/runs/{rid}/segments")
        listed = await c.get("/eval/runs", params={"candidate_version": "v-hi", "status": "completed"})
        other = await c.get("/eval/runs", params={"candidate_version": "nobody"})
        missing = await c.get("/eval/runs/00000000-0000-0000-0000-000000000000")
        return run_, segs, listed, other, missing, rid

    run_, segs, listed, other, missing, rid = drive(body)
    assert run_["status"] == "completed" and run_["looks"] == 1 and run_["seed"] == 5
    assert {o["metric"] for o in run_["overall"]} == {"pass_rate", "quality_mean"}
    assert run_["overall"][0]["candidate"] == 1.0  # v-hi passes every item
    assert segs.status_code == 200 and segs.json() and all(s["eval_run_id"] == rid for s in segs.json())
    assert [x["id"] for x in listed.json()] == [rid] and other.json() == []
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "NOT_FOUND"


def test_duplicate_running_pair_409(db, monkeypatch):
    gate = {}
    executed = []

    async def slow_execute(run_id):
        executed.append(run_id)
        await gate["event"].wait()
        await repo_eval.update_eval_run(run_id, status="completed")

    monkeypatch.setattr(seq, "execute_eval_run", slow_execute)

    async def body(c):
        gate["event"] = asyncio.Event()
        await seed_versions("v0", "v1", "v2")
        # a queued run stored elsewhere blocks the same pair (database check)
        stored = await pl.create_eval_run("v2", "v0", "small", 5, None, ensemble_k=1)
        blocked_db = await c.post("/eval/runs", json={"candidate_version": "v2"})
        await repo_eval.update_eval_run(stored.id, status="completed")
        # 12 concurrent POSTs for one pair: exactly one wins (in-process reservation)
        rs = await asyncio.gather(*(c.post("/eval/runs", json={"candidate_version": "v1"}) for _ in range(12)))
        other_pair = await c.post("/eval/runs", json={"candidate_version": "v2"})
        gate["event"].set()
        await routes_eval.wait_idle()
        again = await c.post("/eval/runs", json={"candidate_version": "v1"})
        gate["event"].set()
        await routes_eval.wait_idle()
        return blocked_db, rs, other_pair, again

    blocked_db, rs, other_pair, again = drive(body)
    assert blocked_db.status_code == 409 and blocked_db.json()["error"]["code"] == "EVAL_ALREADY_RUNNING"
    codes = sorted(r.status_code for r in rs)
    assert codes == [202] + [409] * 11
    assert all(r.json()["error"]["code"] == "EVAL_ALREADY_RUNNING" for r in rs if r.status_code == 409)
    assert other_pair.status_code == 202  # a different pair is not blocked
    assert again.status_code == 202  # reservation released after the run finished
    assert len(executed) == 3


def test_post_run_unknown_version_404_and_bad_suite_422(db, monkeypatch):
    async def noop(run_id):
        await repo_eval.update_eval_run(run_id, status="completed")

    monkeypatch.setattr(seq, "execute_eval_run", noop)

    async def body(c):
        await seed_versions("v0", "v-new")
        a = await c.post("/eval/runs", json={"candidate_version": "ghost"})
        b = await c.post("/eval/runs", json={"candidate_version": "v-new", "suite_id": "no-such-suite"})
        c2 = await c.post("/eval/runs", json={"candidate_version": "v-new", "bogus": 1})
        d = await c.post("/eval/runs", json={"candidate_version": "v-new"})  # nothing stayed reserved
        await routes_eval.wait_idle()
        return a, b, c2, d

    a, b, c2, d = drive(body)
    assert a.status_code == 404 and "ghost" in a.json()["error"]["message"]
    assert b.status_code == 422 and b.json()["error"]["code"] == "EVAL_INVALID"
    assert c2.status_code == 422 and c2.json()["error"]["code"] == "VALIDATION_ERROR"
    assert d.status_code == 202


def test_report_has_all_sections_or_nulls(db, monkeypatch):
    tune(monkeypatch, eval_batch_size=30, eval_max_looks=1, segment_min_pairs=1)
    ScriptedBatches(monkeypatch)

    async def body(c):
        await seed_versions("v0", "v-lo")
        rid = (await c.post("/eval/runs", json={"candidate_version": "v-lo", "seed": 5})).json()["eval_run_id"]
        await poll(c, f"/eval/runs/{rid}", lambda b: b["status"] == "completed")
        empty = (await c.get(f"/eval/runs/{rid}/report")).json()
        # now provide calibration and an A/A result
        report = calibration.CalibrationReport(
            judge_config_hash="other-hash", split="holdout", n=20, kappa_binary=0.7, kappa_ci_low=0.5,
            kappa_ci_high=0.9, kappa_weighted=None, confusion={"tp": 1}, per_language={},
            n_needs_review=0, forced=False,
        )  # fmt: skip

        async def fake_latest():
            return report

        monkeypatch.setattr(calibration, "latest_holdout_report", fake_latest)
        await repo.kv_set("aa:v-lo", json.dumps({"version": "v-lo", "rate": 0.0}))
        full = (await c.get(f"/eval/runs/{rid}/report")).json()
        missing = await c.get("/eval/runs/00000000-0000-0000-0000-000000000000/report")
        return empty, full, missing

    empty, full, missing = drive(body)
    for rep in (empty, full):
        assert set(rep) == {"run", "segments", "clusters", "n_excluded", "calibration", "agreement", "aa"}
        assert rep["run"]["candidate_version"] == "v-lo" and rep["segments"] and rep["clusters"] == []
        assert rep["n_excluded"] == 0
    # scripted batches store no conversations, so there is no agreement data; nothing else exists yet
    assert empty["calibration"] is None and empty["agreement"] is None and empty["aa"] is None
    assert full["calibration"]["kappa_binary"] == 0.7
    assert full["calibration"]["matches_run_judge_config"] is False  # wrong judge config is flagged, not hidden
    assert full["aa"] == {"version": "v-lo", "rate": 0.0}
    assert missing.status_code == 404


def test_rank_orders_by_pass_rate_and_marks_ties(db, monkeypatch):
    tune(monkeypatch, eval_batch_size=30, eval_max_looks=1, segment_min_pairs=1)
    batches = ScriptedBatches(monkeypatch)

    async def body(c):
        await seed_versions("v0", "v-lo", "v-a", "v-hi", "v-b")
        r = await c.post(
            "/eval/rank",
            json={"versions": ["v-lo", "v-a", "v-hi", "v-b"], "baseline_version": "v0", "suite_id": "small", "seed": 5},
        )
        assert r.status_code == 202
        rid = r.json()["rank_id"]
        done = await poll(c, f"/eval/rank/{rid}", lambda b: b["status"] == "completed")
        bad = await c.post("/eval/rank", json={"versions": ["v-a", "v-a"]})
        ghost = await c.post("/eval/rank", json={"versions": ["v-a", "ghost"]})
        empty = await c.post("/eval/rank", json={"versions": []})
        unknown = await c.get("/eval/rank/00000000-0000-0000-0000-000000000000")
        return r.json(), done, bad, ghost, empty, unknown

    posted, done, bad, ghost, empty, unknown = drive(body)
    assert len(posted["eval_run_ids"]) == 4
    rows = {r["version"]: r for r in done["ranking"]}
    order = [r["version"] for r in done["ranking"]]
    assert order[0] == "v-hi" and order[-1] == "v-lo"
    # v-a and v-b both pass ~75% with errors on different items: not distinguishable
    assert rows["v-a"]["tied_with"] == ["v-b"] and rows["v-b"]["tied_with"] == ["v-a"]
    assert rows["v-a"]["rank"] == rows["v-b"]["rank"] == 2
    assert rows["v-a"]["order_certain"] is False and rows["v-hi"]["order_certain"] is True
    assert rows["v-hi"]["rank"] == 1 and rows["v-hi"]["tied_with"] == []
    assert rows["v-lo"]["rank"] == 4 and rows["v-lo"]["tied_with"] == []
    assert rows["v-hi"]["pass_rate"] == 1.0 and rows["v-lo"]["pass_rate"] < rows["v-a"]["pass_rate"]
    assert rows["v-hi"]["verdict"] in {"improved", "equivalent", "inconclusive", "regressed"}
    assert rows["v-lo"]["verdict"] == "regressed"
    assert all(r["flagged_segments"] == [] or all("=" in s for s in r["flagged_segments"]) for r in rows.values())
    assert done["unranked"] == []
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "RANK_INVALID"
    assert ghost.status_code == 404 and "ghost" in ghost.json()["error"]["message"]
    assert empty.status_code == 422
    assert unknown.status_code == 404
    assert len(batches.calls) == 4


def test_tie_detection_needs_shared_evidence_and_ci():
    same = {f"i{k}": 1 for k in range(20)}
    assert rank_mod._tied(same, dict(same), 1, "a", "b") is True  # identical outcomes
    assert rank_mod._tied(same, {"zzz": 0}, 1, "a", "b") is True  # nothing shared: no claim
    worse = {f"i{k}": (1 if k < 10 else 0) for k in range(20)}
    assert rank_mod._tied(same, worse, 1, "a", "b") is False  # 50-point gap on 20 shared items
    assert rank_mod._tied(same, worse, 1, "a", "b") == rank_mod._tied(worse, same, 1, "b", "a")


def test_rank_runs_share_seed_and_baseline_cache(db, monkeypatch):
    """Real pipeline with a stub target: three versions share seed and pool; the baseline runs once."""
    tune(monkeypatch, eval_batch_size=10, eval_max_looks=1, segment_min_pairs=1)
    opened: list[str] = []

    class Stub:
        def __init__(self):
            self.ep = ""

        async def open(self, ctx):
            self.ep = ctx.endpoint_url
            opened.append(ctx.endpoint_url)

        async def send(self, text):
            return AgentReply(reply="I can help with your loan.", latency_ms=1)

        async def close(self):
            pass

    monkeypatch.setattr(pool, "_build_adapter", lambda spec: Stub())

    async def body(c):
        await seed_versions("v0", "v1", "v2", "v3")
        r = await c.post(
            "/eval/rank",
            json={"versions": ["v1", "v2", "v3"], "baseline_version": "v0", "suite_id": "small", "seed": 9,
                  "ensemble_k": 1},
        )  # fmt: skip
        assert r.status_code == 202
        ids = r.json()["eval_run_ids"]
        done = await poll(c, f"/eval/rank/{r.json()['rank_id']}", lambda b: b["status"] == "completed", tries=800)
        runs = [(await c.get(f"/eval/runs/{i}")).json() for i in ids]
        items = [
            sorted(x.item_id for x in await repo_eval.list_eval_items(i)) for i in map(__import__("uuid").UUID, ids)
        ]
        report = (await c.get(f"/eval/runs/{ids[0]}/report")).json()
        return done, runs, items, report

    done, runs, items, report = drive(body)
    assert {r["seed"] for r in runs} == {9} and len({r["judge_config_hash"] for r in runs}) == 1
    assert [r["status"] for r in runs] == ["completed"] * 3  # in the requested order, one after another
    assert items[0] == items[1] == items[2] and len(items[0]) == 10  # same pool, same sample
    assert opened.count("http://agents/v0") == 10  # baseline conversations computed once, then cached
    assert opened.count("http://agents/v1") == 10 and opened.count("http://agents/v3") == 10
    assert len(done["ranking"]) == 3 and all(r["verdict"] for r in done["ranking"])
    # identical stub replies: nobody can be told apart from anybody else
    assert all(len(r["tied_with"]) == 2 for r in done["ranking"])
    assert report["agreement"] is not None and report["agreement"]["n_verdicts"] >= 10
    assert 0.0 <= report["agreement"]["mean"] <= 1.0


def test_failed_run_is_unranked_and_does_not_stop_the_others(db, monkeypatch):
    tune(monkeypatch, eval_batch_size=30, eval_max_looks=1, segment_min_pairs=1)
    inner = ScriptedBatches(monkeypatch)

    async def flaky(eval_run_id, items, batch_no):
        run_ = await repo_eval.get_eval_run(eval_run_id)
        if run_.candidate_version == "v-a":
            raise RuntimeError("boom")
        return await inner(eval_run_id, items, batch_no)

    monkeypatch.setattr(pl, "run_batch", flaky)

    async def body(c):
        await seed_versions("v0", "v-a", "v-hi")
        r = await c.post("/eval/rank", json={"versions": ["v-a", "v-hi"], "seed": 5})
        return await poll(c, f"/eval/rank/{r.json()['rank_id']}", lambda b: b["status"] == "completed")

    done = drive(body)
    assert [r["version"] for r in done["ranking"]] == ["v-hi"]
    assert done["unranked"][0]["version"] == "v-a" and done["unranked"][0]["run_status"] == "failed"


def test_rank_parallelism_read_from_suites_yaml(monkeypatch, tmp_path):
    (tmp_path / "suites.yaml").write_text("rank_parallelism: 3\n")
    s = get_arena_settings().model_copy(update={"arena_config_dir": str(tmp_path)})
    monkeypatch.setattr(rank_mod, "get_arena_settings", lambda: s)
    assert rank_mod.rank_parallelism() == 3
    (tmp_path / "suites.yaml").write_text("rank_parallelism: 0\n")
    assert rank_mod.rank_parallelism() == 1
    (tmp_path / "suites.yaml").write_text("{{ not yaml")
    assert rank_mod.rank_parallelism() == 1
