"""WP-PL-23: A/A test (independent and replicate-pairs modes, Wilson rate, CLI exit code, GET /eval/aa)."""

import argparse
import asyncio
import json
import threading
import zlib
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from agentbase.arena.api.app import app
from agentbase.arena.commands import aa_test
from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import AgentVersion, SegmentResult, TargetSpec
from agentbase.arena.db import repo, repo_eval
from agentbase.arena.db.repo_eval import EvalItemRow
from agentbase.arena.eval import aa
from agentbase.arena.eval import pipeline as pl
from agentbase.arena.eval import segments as seg_mod
from agentbase.arena.eval import sequential as seq
from agentbase.arena.eval import stats as stats_mod
from agentbase.arena.llm.budget import get_budget_guard
from agentbase.arena.runner import killswitch, pool
from agentbase.db.session import engine as db_engine


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def clean_state():
    pool.reset_state()
    killswitch.reset_cache()
    yield
    pool.reset_state()
    killswitch.reset_cache()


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
    yield conn
    outer.rollback()
    conn.close()


def tune(monkeypatch, **kw):
    s = get_arena_settings().model_copy(update=kw)
    for mod in (seq, seg_mod, stats_mod):
        monkeypatch.setattr(mod, "get_arena_settings", lambda s=s: s)
    return s


async def seed_version(v="v0"):
    await repo.upsert_target(
        TargetSpec(id="own", name="own", owner="us", base_url="http://x:9", controllable_env=False, enabled=True)
    )
    await repo.upsert_version(
        AgentVersion(
            id=v, target_id="own", endpoint_url=f"http://agents/{v}", origin="baseline",
            status="candidate", created_at=datetime.now(UTC),
        )
    )  # fmt: skip


class FakeBatches:
    """Replaces pipeline.run_batch; records the salt of every run and stores scripted outcomes."""

    def __init__(self, monkeypatch, outcome):
        self.outcome = outcome
        self.salts: list[str] = []
        self.calls = 0
        monkeypatch.setattr(pl, "run_batch", self)

    async def __call__(self, eval_run_id, items, batch_no):
        meta = await repo_eval.get_eval_meta(eval_run_id)
        self.calls += 1
        self.salts.append(meta["run_salt"])
        assert meta["use_baseline_cache"] is False
        rows = []
        for it in items:
            b, c = self.outcome(it, meta["run_salt"])
            rows.append(
                EvalItemRow(
                    eval_run_id=eval_run_id, item_id=it.item_id, item_kind=it.item_kind, language=it.language,
                    bucket=it.bucket, persona_id=it.persona_id, batch=batch_no, baseline_passed=b,
                    candidate_passed=c, baseline_quality=3, candidate_quality=3,
                )
            )  # fmt: skip
        await repo_eval.upsert_eval_items(rows)
        return []


def identical(it, salt):
    return True, True


def coin(it, salt):
    v = zlib.crc32(f"{it.item_id}|{salt}".encode()) % 2 == 0
    return v, v


def test_independent_mode_runs_n_comparisons(db, monkeypatch):
    tune(monkeypatch, eval_batch_size=10, segment_min_pairs=1)
    fb = FakeBatches(monkeypatch, identical)
    cand_salts = []
    real_create = pl.create_eval_run

    async def spy(*a, **kw):
        cand_salts.append(kw.get("candidate_salt"))
        return await real_create(*a, **kw)

    monkeypatch.setattr(pl, "create_eval_run", spy)

    async def go():
        await seed_version()
        return await aa.run_aa("v0", n=3, suite_id="small", seed=5)

    r = run(go())
    assert r.mode == "independent" and r.n_comparisons == 3
    assert sum(r.verdict_counts.values()) == 3
    assert sorted(set(fb.salts)) == ["aa-0-a", "aa-1-a", "aa-2-a"]  # one distinct salt per comparison
    assert cand_salts == ["aa-0-b", "aa-1-b", "aa-2-b"]  # candidate side has its own salt
    assert 0.0 <= r.rate_ci_low <= r.rate <= r.rate_ci_high <= 1.0


def test_replicate_mode_comparison_count(db, monkeypatch):
    tune(monkeypatch, eval_batch_size=10, segment_min_pairs=1)
    fb = FakeBatches(monkeypatch, coin)

    async def go():
        await seed_version()
        return await aa.run_aa("v0", replicates=4, seed=5)

    r = run(go())
    assert r.mode == "replicate_pairs" and r.n_comparisons == 6  # 4 x 3 / 2
    assert sorted(set(fb.salts)) == [f"aa-rep-{j}" for j in range(4)]
    assert sum(r.verdict_counts.values()) == 6


def test_identical_fake_outputs_give_zero_false_regressions(db, monkeypatch):
    tune(monkeypatch, eval_batch_size=10, segment_min_pairs=1)
    FakeBatches(monkeypatch, identical)

    async def go():
        await seed_version()
        a = await aa.run_aa("v0", n=2, seed=5)
        b = await aa.run_aa("v0", replicates=3, seed=5)
        return a, b

    a, b = run(go())
    for r in (a, b):
        assert r.false_regressions == 0 and r.false_improvements == 0 and r.rate == 0.0
        assert r.target_met is True
        assert r.rate_ci_low == 0.0 and r.rate_ci_high > 0.0  # Wilson never collapses to a point at 0
        assert r.verdict_counts.get("regressed", 0) == 0


def test_segment_flag_counts_as_false_regression(db, monkeypatch):
    tune(monkeypatch, eval_batch_size=10, segment_min_pairs=1)
    FakeBatches(monkeypatch, identical)  # pass_rate verdict will not be "regressed"

    def flagged(flag):
        async def fake(eval_run_id):
            return [
                SegmentResult(
                    eval_run_id=eval_run_id, dimension="language", value="hi", n_pairs=30, baseline_pass_rate=1.0,
                    candidate_pass_rate=0.5, delta=-0.5, ci_low=-0.6, ci_high=-0.4, p_raw=0.001, p_holm=0.01,
                    p_bh=0.01, min_effect_met=True, flagged_regression=flag,
                )
            ]  # fmt: skip

        return fake

    async def go(flag):
        await seed_version()
        monkeypatch.setattr(aa, "_stored_segments", flagged(flag))
        return await aa.run_aa("v0", n=2, seed=5)

    r = run(go(True))
    assert r.false_regressions == 2 and r.rate == 1.0 and r.target_met is False
    assert r.verdict_counts.get("regressed", 0) == 0  # flagged by the segment, not by the overall verdict
    assert run(go(False)).false_regressions == 0
    assert aa.is_false_regression("equivalent", []) is False
    assert aa.is_false_regression("regressed", []) is True


def test_wilson_and_argument_validation():
    lo, hi = aa.wilson(1, 20)
    assert 0.008 < lo < 0.03 and 0.2 < hi < 0.27  # known interval for 1/20
    assert aa.wilson(0, 10)[0] == 0.0 and aa.wilson(10, 10)[1] == 1.0
    for bad in (dict(n=0), dict(n=aa.MAX_COMPARISONS + 1), dict(n=True), dict(replicates=1), dict(replicates=99)):
        with pytest.raises(aa.AAError, match="must be an integer"):
            run(aa.run_aa("v0", **bad))
    with pytest.raises(aa.AAError, match="version"):
        run(aa.run_aa("", n=1))


def _fake_result(rate_hits, n=20):
    return aa.AAResult(
        version="v0", suite_id="small", mode="independent", n_comparisons=n, false_regressions=rate_hits,
        false_improvements=0, rate=rate_hits / n, rate_ci_low=0.0, rate_ci_high=0.3,
        verdict_counts={"regressed": rate_hits}, at=datetime.now(UTC), target_met=rate_hits / n <= 0.05,
    )  # fmt: skip


def test_cli_exit_code_follows_target(monkeypatch, capsys):
    seen = {}

    def fake_for(hits):
        async def fake(version, n=20, suite_id="small", replicates=None, seed=None, ensemble_k=1):
            seen.update(version=version, n=n, suite=suite_id, replicates=replicates, k=ensemble_k)
            return _fake_result(hits)

        return fake

    parser = argparse.ArgumentParser()
    aa_test.register(parser.add_subparsers())
    args = parser.parse_args(["aa-test", "--version", "v0", "--n", "3"])
    monkeypatch.setattr(aa, "run_aa", fake_for(1))  # 1/20 = 0.05 -> met
    assert args.handler(args) == 0
    assert seen == dict(version="v0", n=3, suite="small", replicates=None, k=1)
    monkeypatch.setattr(aa, "run_aa", fake_for(2))  # 0.10 -> not met
    assert args.handler(args) == 1
    assert "rate=0.100" in capsys.readouterr().out

    async def refuse(*a, **k):
        raise aa.AAError("boom")

    monkeypatch.setattr(aa, "run_aa", refuse)
    assert args.handler(args) == 1
    assert "boom" in capsys.readouterr().err


def test_result_available_from_route(db, monkeypatch):
    tune(monkeypatch, eval_batch_size=10, segment_min_pairs=1)
    FakeBatches(monkeypatch, identical)
    client = TestClient(app)

    async def go():
        await seed_version()
        return await aa.run_aa("v0", n=2, seed=5)

    r = run(go())
    got = client.get("/eval/aa", params={"version": "v0"})
    assert got.status_code == 200
    body = got.json()
    assert body["version"] == "v0" and body["n_comparisons"] == 2 and body["mode"] == "independent"
    assert body["rate"] == r.rate and body["target_met"] is True
    assert json.loads(run(repo.kv_get("aa:v0")))["n_comparisons"] == 2
    missing = client.get("/eval/aa", params={"version": f"nope-{uuid4().hex[:6]}"})
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "NOT_FOUND"
    assert client.get("/eval/aa").status_code == 422
