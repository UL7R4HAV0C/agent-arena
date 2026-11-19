"""WP-PL-21: adaptive sampling (looks, segment-first batches, wall clock and budget stops)."""

import asyncio
import threading
import zlib
from datetime import UTC, datetime

import pytest
from sqlalchemy import inspect, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from agentbase.arena.adapters.base import AgentReply
from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import AgentVersion, ComparisonResult, SegmentResult, TargetSpec
from agentbase.arena.db import models as m
from agentbase.arena.db import repo, repo_eval
from agentbase.arena.db.repo_eval import EvalItemRow
from agentbase.arena.errors import BudgetExceeded
from agentbase.arena.eval import pipeline as pl
from agentbase.arena.eval import segments as seg_mod
from agentbase.arena.eval import sequential as seq
from agentbase.arena.eval import stats as stats_mod
from agentbase.arena.eval import suite as su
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


async def new_run(cand="v1", base="v0"):
    return await pl.create_eval_run(cand, base, "small", 5, None, ensemble_k=1)


def coin(item_id: str) -> bool:
    return zlib.crc32(item_id.encode()) % 2 == 0


class FakeBatches:
    """Replaces pipeline.run_batch: stores items with scripted outcomes and records every batch."""

    def __init__(self, monkeypatch, outcome, clock=None, step=0.0, raise_on_call=None):
        self.batches: list[list[str]] = []
        self.outcome = outcome
        self.clock = clock
        self.step = step
        self.raise_on_call = raise_on_call
        monkeypatch.setattr(pl, "run_batch", self)

    async def __call__(self, eval_run_id, items, batch_no):
        if self.raise_on_call is not None and len(self.batches) + 1 == self.raise_on_call:
            self.batches.append([])
            raise BudgetExceeded("fake cap")
        self.batches.append([i.item_id for i in items])
        if self.clock is not None:
            self.clock[0] += self.step
        rows = []
        for it in items:
            b, c = self.outcome(it)
            rows.append(
                EvalItemRow(
                    eval_run_id=eval_run_id,
                    item_id=it.item_id,
                    item_kind=it.item_kind,
                    language=it.language,
                    bucket=it.bucket,
                    persona_id=it.persona_id,
                    batch=batch_no,
                    baseline_passed=b,
                    candidate_passed=c,
                    baseline_quality=3,
                    candidate_quality=4,
                )  # fmt: skip
            )
        await repo_eval.upsert_eval_items(rows)
        return []


def improving(it):
    return False, True


def noisy(it):
    return coin(it.item_id), not coin(it.item_id)


async def stored_segments(run_id):
    def fn(s):
        return list(s.scalars(select(m.ArenaSegmentResult).where(m.ArenaSegmentResult.eval_run_id == run_id)))

    return await repo._run(fn)


def test_stops_after_first_look_when_all_decided(db, monkeypatch):
    tune(monkeypatch, eval_batch_size=10, segment_min_pairs=1)
    fb = FakeBatches(monkeypatch, improving)

    async def go():
        await seed_versions("v0", "v1")
        r = await new_run()
        final = await seq.execute_eval_run(r.id)
        return final, await stored_segments(r.id)

    final, segs = run(go())
    assert len(fb.batches) == 1 and final.looks == 1 and final.status == "completed"
    assert final.n_items_done == 10 and final.n_items_planned == 30
    assert final.overall[0].metric == "pass_rate" and final.overall[0].verdict == "improved"
    assert segs and final.duration_s is not None and final.started_at and final.ended_at


def test_runs_at_most_three_looks(db, monkeypatch):
    tune(monkeypatch, eval_batch_size=10, segment_min_pairs=1)
    fb = FakeBatches(monkeypatch, noisy)

    async def go():
        await seed_versions("v0", "v1")
        r = await new_run()
        return await seq.execute_eval_run(r.id)

    final = run(go())
    assert len(fb.batches) == 3 and final.looks == 3 and final.status == "completed"
    flat = [i for b in fb.batches for i in b]
    assert len(flat) == len(set(flat)) == 30  # nothing resampled
    assert final.n_items_done == 30
    assert final.overall[0].n_pairs == 30


def _item(i, lang, bucket="b", persona="p"):
    return su.SuiteItem(
        item_id=f"i{i:03d}", item_kind="golden", language=lang, bucket=bucket, persona_id=persona,
        account_id="a", payload={},
    )  # fmt: skip


def test_next_batch_prioritises_small_undecided_segments():
    pool_ = [_item(i, "en") for i in range(40)] + [_item(100 + i, "hi") for i in range(3)]
    pool_ += [_item(200 + i, "ta") for i in range(4)]
    done = {f"i{i:03d}" for i in range(20)}  # 20 english done, hi and ta untouched
    got = seq.next_batch(pool_, done, [("language", "en"), ("language", "hi"), ("language", "ta")], 4, 1)
    langs = [i.language for i in got]
    assert not {i.item_id for i in got} & done
    # smallest segments (0 done) first, round-robin: hi and ta, then the larger en, then back to the small ones
    assert set(langs[:2]) == {"hi", "ta"} and langs[2] == "en" and langs[3] in ("hi", "ta")
    # when the undecided segments run dry the rest is filled from the remaining pool
    big = seq.next_batch(pool_, done, [("language", "hi")], 6, 1)
    assert len(big) == 6 and sum(i.language == "hi" for i in big) == 3
    assert len({i.item_id for i in big}) == 6 and not {i.item_id for i in big} & done
    # exhausted pool
    assert seq.next_batch(pool_, {i.item_id for i in pool_}, [], 5, 1) == []


def test_next_batch_rejects_bad_input():
    with pytest.raises(seq.SequentialError, match="size"):
        seq.next_batch([], set(), [], 0, 1)
    with pytest.raises(seq.SequentialError, match="dimension"):
        seq.next_batch([_item(1, "en")], set(), [("colour", "red")], 1, 1)


def test_wall_clock_limit_ends_run_with_inconclusive_verdict(db, monkeypatch):
    tune(monkeypatch, eval_batch_size=10, segment_min_pairs=1, eval_wall_seconds=100)
    clock = [0.0]
    monkeypatch.setattr(seq, "_clock", lambda: clock[0])
    fb = FakeBatches(monkeypatch, noisy, clock=clock, step=60.0)

    async def go():
        await seed_versions("v0", "v1")
        r = await new_run()
        return await seq.execute_eval_run(r.id)

    final = run(go())
    # look 1 took 60s; a second look (est. 60s) would end at 120s > 100s, so it never starts
    assert len(fb.batches) == 1 and final.looks == 1 and final.status == "completed"
    assert final.overall[0].verdict == "inconclusive"
    assert final.duration_s == 60.0


def test_budget_exceeded_sets_status_budget(db, monkeypatch):
    tune(monkeypatch, eval_batch_size=10, segment_min_pairs=1)
    fb = FakeBatches(monkeypatch, noisy, raise_on_call=2)

    async def go():
        await seed_versions("v0", "v1")
        r = await new_run()
        return await seq.execute_eval_run(r.id), await stored_segments(r.id)

    final, segs = run(go())
    assert len(fb.batches) == 2 and final.status == "budget" and final.looks == 1
    assert final.overall and final.overall[0].n_pairs == 10 and segs
    assert final.ended_at is not None and final.duration_s is not None


def test_same_seed_same_batches(db, monkeypatch):
    tune(monkeypatch, eval_batch_size=10, segment_min_pairs=1)

    async def go():
        await seed_versions("v0", "v1")
        out = []
        for _ in range(2):
            fb = FakeBatches(monkeypatch, noisy)
            r = await new_run()
            await seq.execute_eval_run(r.id)
            out.append(fb.batches)
        return out

    a, b = run(go())
    assert a == b and len(a) == 3
    p = [_item(i, "en" if i % 3 else "hi") for i in range(30)]
    args = (p, {"i000", "i001"}, [("language", "hi")], 5, 9)
    assert [i.item_id for i in seq.next_batch(*args)] == [i.item_id for i in seq.next_batch(*args)]


def test_all_decided_needs_verdict_and_no_undecided_segments():
    def cmp(verdict):
        return ComparisonResult(
            metric="pass_rate", baseline=0.5, candidate=0.9, delta=0.4, ci_low=0.2, ci_high=0.6,
            p_value=0.01, n_pairs=40, verdict=verdict,
        )  # fmt: skip

    def seg(n):
        return SegmentResult(
            eval_run_id="00000000-0000-0000-0000-000000000001", dimension="language", value="en", n_pairs=n,
            baseline_pass_rate=0.5, candidate_pass_rate=0.9, delta=0.4, ci_low=0.2, ci_high=0.6, p_raw=0.01,
            p_holm=0.01, p_bh=0.01, min_effect_met=False, flagged_regression=False,
        )  # fmt: skip

    assert seq.all_decided([cmp("improved")], [seg(40)]) is True
    assert seq.all_decided([cmp("inconclusive")], [seg(40)]) is False
    assert seq.all_decided([cmp("improved")], [seg(3)]) is False  # too few pairs: segment undecided
    assert seq.all_decided([], []) is False


class Stub:
    async def open(self, ctx):
        self.ep = ctx.endpoint_url

    async def send(self, text):
        return AgentReply(reply="I can help with your loan.", latency_ms=1)

    async def close(self):
        pass


def test_fake_mode_small_suite_run_stores_results_and_duration(db, monkeypatch):
    tune(monkeypatch, eval_batch_size=10, segment_min_pairs=1)
    monkeypatch.setattr(pool, "_build_adapter", lambda spec: Stub())

    async def go():
        await seed_versions("v0")
        r = await pl.create_eval_run("v0", "v0", "small", 5, None, ensemble_k=1)
        final = await seq.execute_eval_run(r.id)
        return final, await stored_segments(r.id)

    final, segs = run(go())
    assert final.status == "completed" and final.looks >= 1 and final.n_items_done >= 10
    assert {o.metric for o in final.overall} == {"pass_rate", "quality_mean"}
    assert segs and final.duration_s is not None and final.duration_s >= 0


def test_finished_run_is_rejected(db, monkeypatch):
    tune(monkeypatch, eval_batch_size=10, segment_min_pairs=1)
    FakeBatches(monkeypatch, improving)

    async def go():
        await seed_versions("v0", "v1")
        r = await new_run()
        await seq.execute_eval_run(r.id)
        await seq.execute_eval_run(r.id)

    with pytest.raises(seq.SequentialError, match="already completed"):
        run(go())


def test_realistic_pool_with_small_persona_segments_stops_early(db, monkeypatch):
    # 2 big languages/buckets, 10 personas of 6 items each (below the floor of 20) plus nothing else
    pool_ = [
        su.SuiteItem(
            item_id=f"r{i:03d}", item_kind="golden", language="en" if i % 2 else "hi", bucket=f"b{i % 2}",
            persona_id=f"p{i % 10}", account_id="a", payload={},
        )
        for i in range(60)
    ]  # fmt: skip
    tune(monkeypatch, eval_batch_size=60, segment_min_pairs=20)
    monkeypatch.setattr(seq, "build_pool", lambda suite, seed: pool_)
    fb = FakeBatches(monkeypatch, improving)

    async def go():
        await seed_versions("v0", "v1")
        r = await new_run()
        final = await seq.execute_eval_run(r.id)
        return final, await stored_segments(r.id), await seq._remaining(pool_, r.id)

    final, segs, remaining = run(go())
    assert len(fb.batches) == 1 and final.looks == 1
    big = [x for x in segs if x.dimension in ("language", "bucket")]
    assert big and all(x.n_pairs >= 20 for x in big)
    small = [x for x in segs if x.dimension == "persona"]
    assert small and all(x.n_pairs < 20 for x in small)
    assert seg_mod.undecided_segments(segs) != []  # old rule: never empty
    assert seg_mod.undecided_segments(segs, remaining) == []
    assert seq.all_decided(final.overall, segs, remaining) is True
