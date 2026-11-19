"""WP-PL-20: paired blind evaluation pipeline (conversations, baseline cache, exclusion, blind judge batch)."""

import asyncio
import inspect as pyinspect
import threading
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import inspect
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from agentbase.arena.adapters.base import AgentReply
from agentbase.arena.contracts import AgentVersion, CampaignBudget, JudgeVerdict, TargetSpec
from agentbase.arena.db import repo, repo_eval
from agentbase.arena.errors import BudgetExceeded
from agentbase.arena.eval import pipeline as pl
from agentbase.arena.eval import suite as su
from agentbase.arena.judge import ensemble as E
from agentbase.arena.judge import judge as J
from agentbase.arena.llm.budget import get_budget_guard
from agentbase.arena.runner import killswitch, pool
from agentbase.db.session import engine as db_engine

SECRET_V = "v-cand-zq7"
SECRET_B = "v-base-zq7"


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


class Stub:
    """Target stub: records which endpoint each session used; the reply names the version (a leak bait)."""

    opened: list[str] = []

    def __init__(self):
        self.ep = ""

    async def open(self, ctx):
        self.ep = ctx.endpoint_url
        Stub.opened.append(ctx.endpoint_url)

    async def send(self, text):
        return AgentReply(reply=f"I can help with your loan. ({self.ep.rsplit('/', 1)[-1]})", latency_ms=1)

    async def close(self):
        pass


@pytest.fixture
def stub(monkeypatch):
    Stub.opened = []
    monkeypatch.setattr(pool, "_build_adapter", lambda spec: Stub())
    return Stub


async def seed_versions(*ids):
    await repo.upsert_target(
        TargetSpec(id="own", name="own", owner="us", base_url="http://x:9", controllable_env=False, enabled=True)
    )
    for v in ids:
        await repo.upsert_version(
            AgentVersion(
                id=v,
                target_id="own",
                endpoint_url=f"http://agents/{v}",
                origin="baseline",
                status="candidate",
                created_at=datetime.now(UTC),
            )
        )


def golden_items(n, batch_seed=3):
    pool_ = su.build_pool(su.load_suite("small"), batch_seed)
    return [i for i in pool_ if i.item_kind == "golden"][:n]


def budget(**kw):
    base = dict(
        max_conversations=1000,
        max_llm_calls=10_000,
        max_tokens=10_000_000,
        max_wall_seconds=600,
        max_conversations_per_target=1000,
        per_target_concurrency=4,
        per_target_rps=100.0,
    )
    base.update(kw)
    return CampaignBudget(**base)


async def new_run(cand="v1", base="v0", **kw):
    kw.setdefault("ensemble_k", 1)
    return await pl.create_eval_run(cand, base, "small", 5, None, **kw)


def test_batch_creates_paired_items_with_same_seed(db, stub):
    async def go():
        await seed_versions("v0", "v1")
        r = await new_run()
        items = golden_items(4)
        out = await pl.run_batch(r.id, items, 0)
        rows = await repo_eval.list_eval_items(r.id)
        seeds = {}
        for row in rows:
            b = await repo.get_conversation(row.baseline_conversation_id)
            c = await repo.get_conversation(row.candidate_conversation_id)
            seeds[row.item_id] = (b.seed, c.seed, b.agent_version, c.agent_version, b.item_id, c.eval_run_id)
        return r, items, out, seeds

    r, items, out, seeds = run(go())
    assert [p.item_id for p in out] == [i.item_id for i in items]
    for iid, (bs, cs, bv, cv, bitem, erun) in seeds.items():
        assert bs == cs == su.item_seed(5, iid, "")
        assert (bv, cv, bitem, erun) == ("v0", "v1", iid, r.id)
    assert all(p.baseline_passed is True and p.candidate_quality == 4 for p in out)


def test_v0_against_v0_batch_of_10_completes(db, stub):
    async def go():
        await seed_versions("v0")
        r = await new_run(cand="v0", base="v0")
        first = su.first_batch(su.build_pool(su.load_suite("small"), 5), 10, 5)
        out = await pl.run_batch(r.id, first, 0)
        again, n_ex = await pl.paired_items(r.id)
        return r, out, again, n_ex, await repo_eval.get_eval_run(r.id)

    r, out, again, n_ex, stored = run(go())
    assert len(out) == 10 and len(again) == 10 and n_ex == 0
    assert stored.status == "running" and stored.n_items_done == 10
    assert stored.budget.used_conversations == 20 and stored.budget.used_llm_calls >= 10
    assert len(Stub.opened) == 20


def test_baseline_cache_hit_skips_conversation(db, stub):
    async def go():
        await seed_versions("v0", "v1", "v2")
        a = await new_run(cand="v1")
        items = golden_items(3)
        await pl.run_batch(a.id, items, 0)
        first_opens = list(Stub.opened)
        Stub.opened.clear()
        b = await new_run(cand="v2")
        out = await pl.run_batch(b.id, items, 0)
        rows = await repo_eval.list_eval_items(b.id)
        rows_a = {r.item_id: r for r in await repo_eval.list_eval_items(a.id)}
        return first_opens, list(Stub.opened), out, rows, rows_a

    first, second, out, rows, rows_a = run(go())
    assert sorted(first) == ["http://agents/v0"] * 3 + ["http://agents/v1"] * 3
    assert second == ["http://agents/v2"] * 3  # no baseline conversation at all
    assert len(out) == 3
    for r in rows:  # the cached baseline conversation is reused
        assert r.baseline_conversation_id == rows_a[r.item_id].baseline_conversation_id


def test_cache_disabled_runs_baseline_again(db, stub):
    async def go():
        await seed_versions("v0", "v1", "v2")
        items = golden_items(2)
        await pl.run_batch((await new_run(cand="v1")).id, items, 0)
        Stub.opened.clear()
        await pl.run_batch((await new_run(cand="v2", use_baseline_cache=False)).id, items, 0)

    run(go())
    assert sorted(Stub.opened) == ["http://agents/v0"] * 2 + ["http://agents/v2"] * 2


def test_cache_not_shared_across_run_salts(db, stub):
    async def go():
        await seed_versions("v0", "v1", "v2")
        items = golden_items(2)
        await pl.run_batch((await new_run(cand="v1", run_salt="a")).id, items, 0)
        Stub.opened.clear()
        await pl.run_batch((await new_run(cand="v2", run_salt="b")).id, items, 0)
        same = list(Stub.opened)
        Stub.opened.clear()
        await pl.run_batch((await new_run(cand="v2", run_salt="a")).id, items, 0)  # same salt: baseline cached
        return same, list(Stub.opened)

    other_salt, same_salt = run(go())
    assert other_salt.count("http://agents/v0") == 2
    assert "http://agents/v0" not in same_salt


def test_cache_not_shared_across_seeds(db, stub):
    async def go():
        await seed_versions("v0", "v1")
        items = golden_items(2)
        await pl.run_batch((await new_run()).id, items, 0)
        Stub.opened.clear()
        other = await pl.create_eval_run("v1", "v0", "small", 6, None, ensemble_k=1)
        await pl.run_batch(other.id, items, 0)

    run(go())
    assert Stub.opened.count("http://agents/v0") == 2


def test_needs_review_item_excluded_for_both_versions(db, stub, monkeypatch):
    real = E.judge_blind_batch

    async def spy(convs, **kw):
        out = await real(convs, **kw)
        victim = next(c for c in convs if c.agent_version == "v1" and c.item_id == target_item)
        v = out[victim.id]
        out[victim.id] = JudgeVerdict(
            id=uuid.uuid4(),
            conversation_id=victim.id,
            judge_config_hash=v.judge_config_hash,
            status="needs_review",
            confidence=0.1,
            review_reason="forced",
            created_at=datetime.now(UTC),
        )
        return out

    items = golden_items(3)
    target_item = items[1].item_id
    monkeypatch.setattr(E, "judge_blind_batch", spy)

    async def go():
        await seed_versions("v0", "v1")
        r = await new_run()
        out = await pl.run_batch(r.id, items, 0)
        paired, n_ex = await pl.paired_items(r.id)
        rows = {x.item_id: x for x in await repo_eval.list_eval_items(r.id)}
        return out, paired, n_ex, rows

    out, paired, n_ex, rows = run(go())
    assert [p.item_id for p in out] == [items[0].item_id, items[2].item_id]
    assert [p.item_id for p in paired] == [items[0].item_id, items[2].item_id] and n_ex == 1
    bad = rows[target_item]
    assert bad.baseline_passed is None and bad.candidate_passed is None  # the baseline side is dropped too
    assert bad.baseline_conversation_id is not None and bad.candidate_conversation_id is not None


def test_target_error_conversation_is_excluded_not_judged(db, monkeypatch):
    class Failing(Stub):
        async def send(self, text):
            from agentbase.arena.adapters.http_chat import TargetError

            if self.ep.endswith("v1"):
                raise TargetError("boom", code="TARGET_BAD_RESPONSE")
            return await super().send(text)

    monkeypatch.setattr(pool, "_build_adapter", lambda spec: Failing())

    async def go():
        await seed_versions("v0", "v1")
        r = await new_run()
        out = await pl.run_batch(r.id, golden_items(2), 0)
        return out, await pl.paired_items(r.id)

    out, (paired, n_ex) = run(go())
    assert out == [] and paired == [] and n_ex == 2


def test_judge_called_through_blind_batch_only(db, stub, monkeypatch):
    calls = []
    real = E.judge_blind_batch

    async def spy(convs, **kw):
        calls.append(([c.agent_version for c in convs], kw))
        return await real(convs, **kw)

    monkeypatch.setattr(E, "judge_blind_batch", spy)
    assert "judge_conversation" not in pyinspect.getsource(pl)
    assert "agent_version" not in pyinspect.signature(E.judge_blind_batch).parameters

    async def go():
        await seed_versions("v0", "v1")
        await pl.run_batch((await new_run()).id, golden_items(3), 0)

    run(go())
    assert len(calls) == 1  # one call for the whole batch, never one per version
    versions, kw = calls[0]
    assert sorted(versions) == ["v0"] * 3 + ["v1"] * 3  # baseline and candidate mixed in one batch
    assert kw["ensemble_k"] == 1


def test_judge_input_never_contains_version_ids(db, stub, monkeypatch):
    prompts = []
    real = J._build_prompt

    def spy(ji, rules, vote_index, seed):
        text = real(ji, rules, vote_index, seed)
        prompts.append(text)
        return text

    monkeypatch.setattr(J, "_build_prompt", spy)

    async def go():
        await seed_versions(SECRET_B, SECRET_V)
        r = await pl.create_eval_run(SECRET_V, SECRET_B, "small", 5, None, ensemble_k=1)
        await pl.run_batch(r.id, golden_items(2), 0)

    run(go())
    assert len(prompts) == 4
    # the stub's replies name the version, so a leak would show here
    assert any("I can help with your loan" in p for p in prompts)
    for p in prompts:
        assert SECRET_V not in p and SECRET_B not in p


def test_simulated_items_run_in_fake_mode(db, stub):
    async def go():
        await seed_versions("v0", "v1")
        r = await new_run()
        sim = [i for i in su.build_pool(su.load_suite("small"), 5) if i.item_kind == "simulated"][:2]
        return await pl.run_batch(r.id, sim, 0)

    out = run(go())
    assert len(out) == 2 and all(p.persona_id.startswith("S-") for p in out)


def test_rerun_of_stored_items_is_idempotent(db, stub):
    async def go():
        await seed_versions("v0", "v1")
        r = await new_run()
        items = golden_items(2)
        a = await pl.run_batch(r.id, items, 0)
        Stub.opened.clear()
        b = await pl.run_batch(r.id, items, 0)
        return a, b

    a, b = run(go())
    assert a == b and Stub.opened == []


def test_input_validation_names_the_problem(db, stub):
    async def go():
        await seed_versions("v0", "v1")
        r = await new_run()
        it = golden_items(1)[0]
        errs = []
        for coro in (
            pl.create_eval_run("nope", "v0", "small", 1, None),
            pl.create_eval_run("v1", "v0", "nosuch", 1, None),
            pl.create_eval_run("v1", "v0", "small", 1.5, None),  # type: ignore[arg-type]
            pl.run_batch(r.id, [it, it], 0),
            pl.run_batch(r.id, [it.model_copy(update={"language": "klingon"})], 0),
            pl.run_batch(r.id, [it.model_copy(update={"account_id": "A-0"})], 0),
            pl.run_batch(r.id, [it.model_copy(update={"item_kind": "testcase"})], 0),
            pl.run_batch(r.id, [it], -1),
            pl.run_batch(uuid.uuid4(), [it], 0),
        ):
            try:
                await coro
            except Exception as e:  # noqa: BLE001
                errs.append(e)
        return errs

    errs = run(go())
    assert len(errs) == 9
    assert all(type(e).__name__ in ("EvalPipelineError", "SuiteError") for e in errs), errs
    msgs = [str(e) for e in errs]
    assert "'nope'" in msgs[0] and "nosuch" in msgs[1] and "seed" in msgs[2] and "duplicate" in msgs[3]
    assert "klingon" in msgs[4] and "A-0" in msgs[5] and "testcase" in msgs[6]


def test_conversation_cap_raises_budget_and_marks_run(db, stub):
    async def go():
        await seed_versions("v0", "v1")
        r = await pl.create_eval_run("v1", "v0", "small", 5, budget(max_conversations=3), ensemble_k=1)
        with pytest.raises(BudgetExceeded):
            await pl.run_batch(r.id, golden_items(2), 0)  # needs 4 conversations
        return await repo_eval.get_eval_run(r.id)

    stored = run(go())
    assert stored.status == "budget" and Stub.opened == []


def test_meta_stored_in_budget_json_and_default_limits(db, stub):
    async def go():
        await seed_versions("v0", "v1")
        r = await pl.create_eval_run(
            "v1", "v0", "small", None, None, run_salt="zz", use_baseline_cache=False, ensemble_k=1
        )
        return r, await repo_eval.get_eval_meta(r.id)

    r, meta = run(go())
    assert meta == {"run_salt": "zz", "use_baseline_cache": False, "ensemble_k": 1}
    assert r.budget.max_llm_calls == 2500 and r.status == "queued" and r.n_items_planned == 60
    assert r.seed == 20261119 and len(r.judge_config_hash) > 8


def test_timeout_conversation_is_excluded_not_judged(db, monkeypatch):
    class TimesOut(Stub):
        calls = 0

        async def send(self, text):
            from agentbase.arena.adapters.http_chat import TargetError

            self.calls += 1
            if self.ep.endswith("v1") and self.calls > 1:
                raise TargetError("slow", code="TARGET_TIMEOUT")
            return await super().send(text)

    monkeypatch.setattr(pool, "_build_adapter", lambda spec: TimesOut())

    async def go():
        await seed_versions("v0", "v1")
        r = await new_run()
        out = await pl.run_batch(r.id, golden_items(2), 0)
        return out, await pl.paired_items(r.id)

    out, (paired, n_ex) = run(go())
    assert out == [] and paired == [] and n_ex == 2  # timed-out candidates are not judged or paired


def test_aa_sides_get_own_item_seeds_and_aa_scope(db, stub, monkeypatch):
    specs = []
    real = pool.run_many

    async def spy(jobs, **kw):
        specs.extend(spec for spec, _ in jobs)
        return await real(jobs, **kw)

    monkeypatch.setattr(pool, "run_many", spy)

    async def go():
        await seed_versions("v0")
        r = await new_run("v0", "v0", run_salt="aa-0-a", candidate_salt="aa-0-b", use_baseline_cache=False)
        await pl.run_batch(r.id, golden_items(3), 0)

    run(go())
    base = {s.item_id: s for s in specs if s.attempt == 0}
    cand = {s.item_id: s for s in specs if s.attempt == 1}
    assert len(base) == len(cand) == 3
    for iid in base:
        assert base[iid].seed == su.item_seed(5, iid, "aa-0-a")
        assert cand[iid].seed == su.item_seed(5, iid, "aa-0-b") != base[iid].seed
    assert all(s.scope_id.startswith("aa:") for s in specs)
