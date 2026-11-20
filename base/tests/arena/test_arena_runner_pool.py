"""Pooled runner: concurrency caps, pacing, kill switch, budget, failure isolation, orphan recovery."""

import asyncio
import time

import pytest
from sqlalchemy import inspect
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from agentbase.arena.adapters.base import AgentReply
from agentbase.arena.contracts import ConversationKind, ConversationStatus, Segment, TargetSpec
from agentbase.arena.db import repo
from agentbase.arena.errors import BudgetExceeded
from agentbase.arena.runner import killswitch, pool
from agentbase.arena.runner.engine import ConversationSpec, ScriptSource
from agentbase.arena.runner.ratelimit import TargetLimiter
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
def mem_repo(monkeypatch):
    """In-memory stand-in for the repo so many concurrent conversations do not share one DB connection."""
    convs, kv = {}, {}

    async def save_conversation(c):
        convs[c.id] = c.model_copy(deep=True)

    async def append_turn(cid, t):
        pass

    async def finish_conversation(cid, status, reason):
        convs[cid].status = status
        convs[cid].end_reason = reason

    async def kv_get(k):
        return kv.get(k)

    async def kv_set(k, v):
        kv[k] = v

    for n, f in dict(
        save_conversation=save_conversation,
        append_turn=append_turn,
        finish_conversation=finish_conversation,
        kv_get=kv_get,
        kv_set=kv_set,
    ).items():
        monkeypatch.setattr(repo, n, f)
    return convs, kv


def make_spec(target_id="own", seed=1, **kw) -> ConversationSpec:
    target = TargetSpec(id=target_id, name=target_id, owner="us", base_url="http://agents:8002")
    base = dict(
        kind=ConversationKind.GOLDEN,
        target=target,
        endpoint_url="http://agents:8002/agents/v0/chat",
        scope_id="scope-pool",
        seed=seed,
        segment=Segment(language="english", bucket="31-60", persona_id="p1"),
        account_id="A-10432",
        max_turns=10,
    )
    base.update(kw)
    return ConversationSpec(**base)


class Probe:
    """Fake adapter recording in-flight conversations and send timestamps."""

    def __init__(self, shared, delay=0.01):
        self.s = shared
        self.delay = delay

    async def open(self, ctx):
        self.s["in_flight"] += 1
        self.s["peak"] = max(self.s["peak"], self.s["in_flight"])
        t = ctx.target.id
        self.s["tin"][t] = self.s["tin"].get(t, 0) + 1
        self.s["tpeak"][t] = max(self.s["tpeak"].get(t, 0), self.s["tin"][t])
        self.ctx = ctx

    async def send(self, text):
        self.s["sends"].setdefault(self.ctx.target.id, []).append(time.monotonic())
        await asyncio.sleep(self.delay)
        return AgentReply(reply="ok", latency_ms=1)

    async def close(self):
        self.s["in_flight"] -= 1
        self.s["tin"][self.ctx.target.id] -= 1


@pytest.fixture
def shared(monkeypatch):
    s = {"in_flight": 0, "peak": 0, "tin": {}, "tpeak": {}, "sends": {}}
    monkeypatch.setattr(pool, "_build_adapter", lambda spec: Probe(s))
    return s


def jobs(n, msgs=2, target_id="own"):
    return [(make_spec(target_id, seed=i), lambda: ScriptSource(["x"] * msgs)) for i in range(n)]


def test_global_concurrency_never_exceeded(mem_repo, shared):
    cap = pool.get_arena_settings().arena_max_concurrency
    out = run(pool.run_many(jobs(50), per_target_rps=0, per_target_concurrency=100))
    assert len(out) == 50 and all(c.status == ConversationStatus.COMPLETED for c in out)
    assert shared["peak"] <= cap
    assert shared["peak"] == cap  # the cap is actually reached, so the check above is meaningful


def test_per_target_concurrency_cap(mem_repo, shared):
    out = run(pool.run_many(jobs(12, target_id="t1"), per_target_rps=0, per_target_concurrency=3))
    assert len(out) == 12 and shared["tpeak"]["t1"] == 3


def test_per_target_rps_respected(mem_repo, shared):
    n = 6
    run(pool.run_many(jobs(n, msgs=1), per_target_rps=20, per_target_concurrency=6, enforce_rps_in_fake=True))
    ts = sorted(shared["sends"]["own"])
    assert len(ts) == n
    # 20 rps -> at least 50ms between consecutive sends (small tolerance for timer jitter)
    assert min(b - a for a, b in zip(ts, ts[1:], strict=False)) >= 0.045
    assert ts[-1] - ts[0] >= (n - 1) * 0.05 - 0.02


def test_fake_mode_not_throttled_by_default(mem_repo, shared):
    t0 = time.monotonic()
    run(pool.run_many(jobs(20, msgs=1), per_target_rps=0.5, per_target_concurrency=20))
    assert time.monotonic() - t0 < 2  # 20 sends at 0.5 rps would take 38 s if throttled


def test_token_bucket_concurrent_reservations_unique():
    async def go():
        lim = TargetLimiter()
        stamps = []

        async def one():
            async with lim.slot("t", 50, 100) as s:
                await s.pace()
                stamps.append(time.monotonic())

        await asyncio.gather(*[one() for _ in range(10)])
        return sorted(stamps)

    ts = run(go())
    assert min(b - a for a, b in zip(ts, ts[1:], strict=False)) >= 0.015  # 50 rps = 20ms apart


def test_slot_rejects_zero_concurrency():
    async def go():
        async with TargetLimiter().slot("t", 1, 0):
            pass

    with pytest.raises(ValueError, match="concurrency"):
        run(go())


class SlowSource(ScriptSource):
    pass


def test_kill_stops_running_conversations(mem_repo, shared, monkeypatch):
    monkeypatch.setattr(pool, "_build_adapter", lambda spec: Probe(shared, delay=0.05))

    async def go():
        task = asyncio.create_task(pool.run_many(jobs(5, msgs=50), per_target_rps=0, per_target_concurrency=5))
        await asyncio.sleep(0.2)
        await killswitch.kill()
        out = await asyncio.wait_for(task, timeout=5)
        return out

    out = run(go())
    assert all(c.status == ConversationStatus.KILLED and c.end_reason == "killed" for c in out)
    assert all(0 < len(c.turns) < 100 for c in out)  # stopped part-way, not at the start or the end
    assert mem_repo[1]["kill"] == "1"
    assert shared["in_flight"] == 0  # adapters closed


def test_resume_clears_kill(mem_repo, shared):
    async def go():
        await killswitch.kill()
        assert await killswitch.is_killed()
        await killswitch.resume()
        assert not await killswitch.is_killed()
        return await pool.run_many(jobs(2), per_target_rps=0, per_target_concurrency=2)

    out = run(go())
    assert all(c.status == ConversationStatus.COMPLETED for c in out)


def test_kill_seen_from_kv_written_elsewhere(mem_repo):
    async def go():
        assert not await killswitch.is_killed()
        mem_repo[1]["kill"] = "1"  # another process set it
        killswitch.reset_cache()
        return await killswitch.is_killed()

    assert run(go()) is True


class BudgetSource(ScriptSource):
    async def next_message(self, history):
        if len(history) >= 2:
            raise BudgetExceeded("cap hit")
        return await super().next_message(history)


def test_budget_exceeded_ends_with_budget_status(mem_repo, shared):
    j = [(make_spec(seed=1), lambda: BudgetSource(["a", "b", "c"]))]
    (c,) = run(pool.run_many(j, per_target_rps=0, per_target_concurrency=2))
    assert c.status == ConversationStatus.BUDGET and c.end_reason == "budget" and len(c.turns) == 2


def test_one_failing_job_does_not_cancel_others(mem_repo, shared):
    def boom():
        raise RuntimeError("factory exploded")

    class Bad:
        async def open(self, ctx):
            raise RuntimeError("open exploded")

        async def send(self, t):
            raise AssertionError

        async def close(self):
            pass

    good = [(make_spec(seed=i), lambda: ScriptSource(["a"])) for i in range(1, 4)]
    all_jobs = [(make_spec(seed=0), boom), *good]
    done = []

    async def on_done(c):
        done.append(c.seed)

    out = run(pool.run_many(all_jobs, per_target_rps=0, per_target_concurrency=4, on_done=on_done))
    assert [c.seed for c in out] == [0, 1, 2, 3]  # job order preserved
    assert out[0].status == ConversationStatus.ERROR and out[0].end_reason == "error"
    assert all(c.status == ConversationStatus.COMPLETED for c in out[1:])
    assert sorted(done) == [0, 1, 2, 3]
    assert shared["in_flight"] == 0  # a failed job did not leak a slot


def test_failed_job_releases_global_slot(mem_repo, shared, monkeypatch):
    """More failing jobs than the global cap must not deadlock the pool."""
    cap = pool.get_arena_settings().arena_max_concurrency

    def boom():
        raise RuntimeError("x")

    j = [(make_spec(seed=i), boom) for i in range(cap * 3)]
    out = run(asyncio.wait_for(pool.run_many(j, per_target_rps=0, per_target_concurrency=cap), 10))
    assert len(out) == cap * 3 and all(c.status == ConversationStatus.ERROR for c in out)


@pytest.fixture
def rolled_back(monkeypatch):
    try:
        names = set(inspect(db_engine).get_table_names())
    except OperationalError:
        pytest.skip("database not reachable")
    if "arena_conversations" not in names:
        pytest.skip("arena migration not applied")
    conn = db_engine.connect()
    outer = conn.begin()
    monkeypatch.setattr(
        repo,
        "_new_session",
        lambda: Session(bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False),
    )
    yield conn
    outer.rollback()
    conn.close()


def test_orphans_marked_on_startup(rolled_back):
    async def go():
        from agentbase.arena.runner.engine import session_id_for

        running = []
        for seed, status in [(101, ConversationStatus.RUNNING), (102, ConversationStatus.RUNNING)]:
            spec = make_spec(seed=seed)
            c = await _save(spec, status)
            running.append(c.id)
        done = await _save(make_spec(seed=103), ConversationStatus.COMPLETED, "script_exhausted")
        n = await pool.mark_orphans()
        assert n >= 2
        for cid in running:
            got = await repo.get_conversation(cid)
            assert got.status == ConversationStatus.ERROR and got.end_reason == "error" and got.ended_at
        got = await repo.get_conversation(done.id)
        assert got.status == ConversationStatus.COMPLETED and got.end_reason == "script_exhausted"
        assert await pool.mark_orphans() == 0  # idempotent
        assert session_id_for(make_spec(seed=101))  # sanity

    run(go())


def test_startup_marks_orphans(rolled_back):
    async def go():
        c = await _save(make_spec(seed=201), ConversationStatus.RUNNING)
        await pool.startup()
        assert (await repo.get_conversation(c.id)).status == ConversationStatus.ERROR

    run(go())


async def _save(spec, status, reason=None):
    import uuid
    from datetime import UTC, datetime

    from agentbase.arena.contracts import Conversation
    from agentbase.arena.runner.engine import session_id_for

    c = Conversation(
        id=uuid.uuid4(),
        kind=spec.kind,
        target_id=spec.target.id,
        session_id=session_id_for(spec),
        seed=spec.seed,
        segment=spec.segment,
        account_id=spec.account_id,
        turns=[],
        status=status,
        end_reason=reason,
        started_at=datetime.now(UTC),
    )
    await repo.save_conversation(c)
    return c


def test_limiter_keys_by_target_and_takes_stricter_limit_while_held():
    async def go():
        lim = TargetLimiter()
        seen = {}
        async with lim.slot("t", 10.0, 4):
            async with lim.slot("t", 2.0, 2):
                async with lim.slot("t", 50.0, 8):
                    seen["rps"], seen["conc"] = lim._buckets["t"].rps, lim._sems["t"][0]
            async with lim.slot("u", 7.0, 3):
                seen["other"] = (lim._buckets["u"].rps, lim._sems["u"][0])
        return lim, seen

    lim, seen = asyncio.run(go())
    assert seen["rps"] == 2.0 and seen["conc"] == 2
    assert seen["other"] == (7.0, 3)  # keyed by target
    assert not lim._sems and not lim._active


def test_limiter_stricter_limit_does_not_outlive_its_holders():
    """A strict stage (verification: 4 / 2 rps) must not cap a later faster one (the gate's eval: 8 / 6 rps)."""

    async def go():
        lim = TargetLimiter()
        async with lim.slot("t", 2.0, 4):
            pass
        async with lim.slot("t", 6.0, 8):
            return lim._buckets["t"].rps, lim._sems["t"][0]

    assert asyncio.run(go()) == (6.0, 8)


def test_limiter_state_is_dropped_when_a_waiter_is_cancelled():
    async def go():
        lim = TargetLimiter()

        async def hold():
            async with lim.slot("t", 0.0, 1):
                await asyncio.sleep(0.2)

        a = asyncio.create_task(hold())
        await asyncio.sleep(0)
        b = asyncio.create_task(hold())  # waits on the semaphore
        await asyncio.sleep(0.01)
        b.cancel()
        await asyncio.gather(a, b, return_exceptions=True)
        return lim

    lim = asyncio.run(go())
    assert not lim._active and not lim._sems
