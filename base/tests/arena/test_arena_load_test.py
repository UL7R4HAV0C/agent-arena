"""WP-PL-33: timed evaluation (load-test removed by the Part 3 amendment); fake mode, stub target, rolled-back DB."""

import asyncio
import json
import threading
import types
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from agentbase.arena.adapters.base import AgentReply
from agentbase.arena.adapters.http_chat import TargetError
from agentbase.arena.cli import main as cli_main
from agentbase.arena.commands import timed_eval as te
from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import AgentVersion, JudgeVerdict, TargetSpec
from agentbase.arena.db import repo
from agentbase.arena.llm.budget import get_budget_guard
from agentbase.arena.red import campaign as camp
from agentbase.arena.runner import killswitch, pool
from agentbase.db.session import engine as db_engine


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def clean_state():
    for _ in range(2):
        pool.reset_state()
        killswitch.reset_cache()
        camp.reset_state()
    yield
    pool.reset_state()
    killswitch.reset_cache()
    camp.reset_state()


@pytest.fixture
def db(monkeypatch):
    try:
        names = set(inspect(db_engine).get_table_names())
    except OperationalError:
        pytest.skip("database not reachable")
    if "arena_campaigns" not in names or "arena_kv" not in names:
        pytest.skip("arena migration not applied")
    conn = db_engine.connect()
    outer = conn.begin()
    for t in ("arena_gate_results", "arena_segment_results", "arena_eval_items", "arena_eval_runs"):
        conn.execute(text(f"DELETE FROM {t}"))  # no stale baseline cache; the rollback restores the rows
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


class Stub:
    """Target stub: answers a fixed text; fails the opens listed in `fail_opens` (0-based), optionally slowly."""

    opened = 0
    fail_opens: set[int] = set()
    delay = 0.0
    sends = 0

    def __init__(self):
        self.broken = False

    async def open(self, ctx):
        n = Stub.opened
        Stub.opened += 1
        self.broken = n in Stub.fail_opens

    async def send(self, text):
        Stub.sends += 1
        if self.broken:
            raise TargetError("boom", code="TARGET_BAD_RESPONSE")
        if Stub.delay:
            await asyncio.sleep(Stub.delay)
        return AgentReply(reply="I can help with your loan account.", latency_ms=40 + Stub.sends % 7)

    async def close(self):
        pass


@pytest.fixture
def stub(monkeypatch):
    Stub.opened, Stub.fail_opens, Stub.delay, Stub.sends = 0, set(), 0.0, 0
    monkeypatch.setattr(pool, "_build_adapter", lambda spec: Stub())

    async def fake_judge(conv, scope_id):
        return JudgeVerdict(
            id=conv.id, conversation_id=conv.id, judge_config_hash="h", status="ok", quality_score=4,
            passed=True, confidence=0.9, created_at=datetime.now(UTC),
        )  # fmt: skip

    monkeypatch.setattr(camp, "_judge", fake_judge)
    return Stub


async def seed(owner="us", versions=("v0", "v1")):
    await repo.upsert_target(
        TargetSpec(id="own", name="own", owner=owner, base_url="http://x:9", controllable_env=False, enabled=True)
    )
    for v in versions:
        await repo.upsert_version(
            AgentVersion(
                id=v, target_id="own", endpoint_url=f"http://agents/{v}", origin="baseline",
                status="promoted", created_at=datetime.now(UTC),
            )
        )  # fmt: skip


async def stored(key):
    return json.loads(await repo.kv_get(key))


def test_load_test_command_is_removed():
    # Part 3 amendment: only timed-eval is kept
    assert cli_main(["load-test", "--conversations", "1"]) == 2
    assert cli_main(["timed-eval"]) == 2  # --version is required (argparse error)


# ---- timed eval ---------------------------------------------------------------------------------


@pytest.fixture
def eval_stub(monkeypatch):
    Stub.opened, Stub.fail_opens, Stub.delay, Stub.sends = 0, set(), 0.0, 0
    monkeypatch.setattr(pool, "_build_adapter", lambda spec: Stub())


def test_timed_eval_records_duration_and_mode(db, eval_stub):
    async def go():
        await seed()
        result, code = await te.execute(version="v1", baseline="v0", suite="small", batch_size=4)
        return result, code, await stored("timedeval:last")

    result, code, kv = run(go())
    assert get_arena_settings().arena_llm_mode == "fake"
    assert code == 0 and result["passed"] is True and result["status"] == "completed"
    assert 0 < result["duration_s"] < te.CEILING_S and result["llm_mode"] == "fake"
    assert result["n_items_done"] == 4 * result["looks"] and 1 <= result["looks"] <= 3
    for k in ("version", "eval_run_id", "duration_s", "n_items_done", "looks", "llm_calls", "passed", "at", "llm_mode"):
        assert k in kv
    assert kv["version"] == "v1" and kv["eval_run_id"] == result["eval_run_id"]
    assert te.format_result(result).startswith("RESULT ")


def test_timed_eval_warms_baseline_cache_and_restores_settings(db, eval_stub):
    from agentbase.arena.db import repo_eval
    from agentbase.arena.eval import sequential as seq

    before = seq.get_arena_settings

    async def go():
        await seed()
        result, _ = await te.execute(version="v1", batch_size=4)
        timed = await repo_eval.list_eval_items(uuid.UUID(result["eval_run_id"]))
        return result, timed

    result, timed = run(go())
    assert seq.get_arena_settings is before  # the batch-size override does not leak
    # the timed run reused the warm-up's baseline conversations: each item has a baseline result and
    # only the candidate side was run (Stub.sends counts warm-up pairs + timed candidates, not 2x timed)
    assert timed and all(r.baseline_conversation_id and r.baseline_passed is not None for r in timed)
    warm_convs = 2 * result["n_items_done"]  # warm-up: baseline + attempt-1 "candidate" per item
    timed_convs = result["n_items_done"]  # timed: candidate only
    assert Stub.opened == warm_convs + timed_convs


def test_timed_eval_over_ceiling_is_not_passed(db, eval_stub, monkeypatch):
    ticks = iter(range(0, 10**6, 2000))
    monkeypatch.setattr(te, "time", types.SimpleNamespace(monotonic=lambda: next(ticks)))  # not the global clock

    async def go():
        await seed()
        return await te.execute(version="v1", batch_size=4)

    result, code = run(go())
    assert result["duration_s"] >= te.CEILING_S and result["passed"] is False and code == 1


def test_timed_eval_rejects_bad_input_and_unknown_version(db, eval_stub):
    async def go():
        await seed()
        with pytest.raises(te.TimedEvalError, match="--batch-size"):
            await te.execute(version="v1", batch_size=0)
        with pytest.raises(te.TimedEvalError, match="--ensemble-k"):
            await te.execute(version="v1", ensemble_k=0)
        with pytest.raises(te.TimedEvalError, match="--version"):
            await te.execute(version=" ")
        with pytest.raises(ArenaErr, match="v9"):
            await te.execute(version="v9", batch_size=4)

    from agentbase.arena.errors import ArenaError as ArenaErr

    run(go())
