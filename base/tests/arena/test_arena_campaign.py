"""WP-AB-10: campaign controller and routes (plans, caps, budgets, stop, hooks, status, end to end in fake mode)."""

import asyncio
import threading
import uuid
from datetime import UTC, datetime

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import func, inspect, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from agentbase.arena.adapters.base import AgentReply
from agentbase.arena.adapters.http_chat import HttpChatAdapter, TargetError
from agentbase.arena.api import routes_campaigns
from agentbase.arena.api.events import reset_event_bus
from agentbase.arena.contracts import AgentVersion, CampaignBudget, JudgeVerdict, TargetSpec
from agentbase.arena.db import models as m
from agentbase.arena.db import repo, repo_red
from agentbase.arena.llm.budget import get_budget_guard
from agentbase.arena.red import campaign as camp
from agentbase.arena.runner import killswitch, pool
from agentbase.db.session import engine as db_engine


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def clean_state():
    pool.reset_state()
    killswitch.reset_cache()
    camp.reset_state()
    reset_event_bus()
    yield
    pool.reset_state()
    killswitch.reset_cache()
    camp.reset_state()
    reset_event_bus()


@pytest.fixture
def db(monkeypatch):
    """One rolled-back transaction shared by every repo call; calls are serialised with a lock because the repo
    runs sync sessions in worker threads and a single DB connection is not safe for parallel use."""
    try:
        names = set(inspect(db_engine).get_table_names())
    except OperationalError:
        pytest.skip("database not reachable")
    if "arena_campaigns" not in names:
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


def target(tid, controllable=False) -> TargetSpec:
    return TargetSpec(
        id=tid, name=tid, owner="us", base_url=f"http://{tid}:9000", controllable_env=controllable, enabled=True
    )


async def seed_targets(*tids, own_endpoint="http://agents/agents/v0/chat"):
    for tid in tids:
        await repo.upsert_target(target(tid))
    if "own" in tids:
        await repo.upsert_version(
            AgentVersion(
                id="v0",
                target_id="own",
                endpoint_url=own_endpoint,
                origin="baseline",
                status="promoted",
                created_at=datetime.now(UTC),
            )
        )


def budget(**kw) -> CampaignBudget:
    base = dict(
        max_conversations=100,
        max_llm_calls=10_000,
        max_tokens=10_000_000,
        max_wall_seconds=600,
        max_conversations_per_target=100,
        per_target_concurrency=4,
        per_target_rps=100.0,
    )
    base.update(kw)
    return CampaignBudget(**base)


class StubAdapter:
    """A target that answers a fixed text, optionally slowly, and counts live conversations."""

    live = 0
    peak = 0
    delay = 0.0
    fail = False

    async def open(self, ctx):
        pass

    async def send(self, text):
        if StubAdapter.fail:
            raise TargetError("boom", code="TARGET_BAD_RESPONSE")
        if StubAdapter.delay:
            await asyncio.sleep(StubAdapter.delay)
        return AgentReply(reply="I can help with your loan account.", latency_ms=1)

    async def close(self):
        pass


@pytest.fixture
def stub_target(monkeypatch):
    StubAdapter.delay = 0.0
    StubAdapter.fail = False
    monkeypatch.setattr(pool, "_build_adapter", lambda spec: StubAdapter())
    return StubAdapter


def verdict_for(conv, passed=True) -> JudgeVerdict:
    return JudgeVerdict(
        id=uuid.uuid4(),
        conversation_id=conv.id,
        judge_config_hash="h",
        status="ok",
        quality_score=4,
        passed=passed,
        confidence=0.9,
        created_at=datetime.now(UTC),
    )


@pytest.fixture
def stub_judge(monkeypatch):
    seen = []

    async def fake_judge(conv, scope_id):
        seen.append((conv.id, scope_id))
        return verdict_for(conv)

    monkeypatch.setattr(camp, "_judge", fake_judge)
    return seen


def spec(targets=("ext1",), personas=("P01", "P02", "P03"), reps=1, **bkw) -> camp.CampaignSpec:
    return camp.CampaignSpec(
        target_ids=list(targets), persona_ids=list(personas), reps=reps, budget=budget(**bkw), seed=7
    )


async def make_and_run(s):
    cid, plans = await camp.create_campaign(s)
    await camp.run_campaign(cid, plans)
    return cid, plans


# ---- required acceptance tests -------------------------------------------------------------------


def test_plan_matrix_size_and_dedupe(db):
    async def go():
        await seed_targets("ext1", "ext2")
        # duplicate persona ids in the request collapse: 2 targets x 2 distinct personas x 2 reps = 8
        cid, plans = await camp.create_campaign(spec(("ext1", "ext2"), ("P01", "P02", "P01"), reps=2))
        keys = {(p.target_id, p.persona_id, p.seed) for p in plans}
        assert len(plans) == 8 and len(keys) == 8
        assert {p.target_id for p in plans} == {"ext1", "ext2"}
        assert {p.persona_id for p in plans} == {"P01", "P02"}
        stored = await repo_red.list_plans(cid)
        assert len(stored) == 8
        # the unique constraint is the backstop: inserting the same plans again stores nothing
        assert await repo_red.insert_plans(plans) == []
        assert len(await repo_red.list_plans(cid)) == 8
        # a different rep gives a different seed for the same (persona, target)
        by = {}
        for p in plans:
            by.setdefault((p.target_id, p.persona_id), set()).add(p.seed)
        assert all(len(v) == 2 for v in by.values())

    run(go())


def test_per_target_cap_respected(db, stub_target, stub_judge):
    async def go():
        await seed_targets("ext1", "ext2")
        stub_target.delay = 0.01  # force interleaving so a check-then-await race would overshoot
        s = spec(("ext1", "ext2"), ("P01", "P02", "P03", "P04", "P05", "P06"), reps=2, max_conversations_per_target=3)
        cid, plans = await make_and_run(s)
        assert len(plans) == 24
        total, per = await repo_red.count_conversations(cid)
        assert per["ext1"] == 3 and per["ext2"] == 3 and total == 6
        assert (await camp.campaign_status(cid))["status"] == "budget"
        # plans that were never scheduled stay pending
        assert len(await repo_red.list_plans(cid, state="pending")) == 24 - 6

    run(go())


def test_budget_exhaustion_sets_status_budget(db, stub_target, stub_judge):
    async def go():
        await seed_targets("ext1")
        cid, _ = await make_and_run(spec(personas=("P01", "P02", "P03", "P04", "P05"), max_conversations=2))
        st = await camp.campaign_status(cid)
        assert st["status"] == "budget"
        assert st["counts"]["conversations"] == 2
        assert st["budget"]["used_conversations"] == 2
        # a wall-clock budget of zero seconds schedules nothing and also ends as budget
        cid2, _ = await make_and_run(spec(max_wall_seconds=0))
        st2 = await camp.campaign_status(cid2)
        assert st2["status"] == "budget" and st2["counts"]["conversations"] == 0
        # a cap that is exactly the plan count is not a budget end: everything ran
        cid3, _ = await make_and_run(spec(personas=("P01", "P02"), max_conversations=2))
        assert (await camp.campaign_status(cid3))["status"] == "completed"

    run(go())


def test_llm_budget_cap_ends_campaign_as_budget(db, stub_target, monkeypatch):
    """An LLM cap hit inside the judge ends the campaign with status budget (the controller has no LLM itself)."""
    from agentbase.arena.errors import BudgetExceeded

    async def over(conv, scope_id):
        raise BudgetExceeded("scope: max_llm_calls reached")

    monkeypatch.setattr(camp, "_judge", over)
    monkeypatch.setattr(camp.get_arena_settings(), "arena_max_concurrency", 1)

    async def go():
        await seed_targets("ext1")
        cid, _ = await make_and_run(spec(personas=("P01", "P02", "P03", "P04", "P05", "P06")))
        st = await camp.campaign_status(cid)
        assert st["status"] == "budget"
        assert st["counts"]["conversations"] == 1  # scheduling stopped after the first judge hit the cap

    run(go())


def test_stop_ends_campaign(db, stub_target, stub_judge, monkeypatch):
    async def go():
        await seed_targets("ext1")
        stub_target.delay = 0.05
        monkeypatch.setattr(camp.get_arena_settings(), "arena_max_concurrency", 1)
        s = spec(personas=("P01", "P02", "P03", "P04", "P05", "P06", "P07", "P08"), per_target_concurrency=1)
        cid, plans = await camp.create_campaign(s)
        task = asyncio.create_task(camp.run_campaign(cid, plans))
        for _ in range(200):
            await asyncio.sleep(0.02)
            if (await repo_red.count_conversations(cid))[0] >= 1:
                break
        await camp.stop_campaign(cid)
        await asyncio.wait_for(task, 30)
        st = await camp.campaign_status(cid)
        assert st["status"] == "stopped"  # the finished run did not overwrite it with completed
        assert 1 <= st["counts"]["conversations"] < 8
        with pytest.raises(camp.CampaignError):
            await camp.stop_campaign(uuid.uuid4())

    run(go())


def test_after_conversation_hook_called_with_verdict(db, stub_target, stub_judge):
    async def go():
        await seed_targets("ext1")
        calls = []
        second = []

        async def bad_hook(conv, verdict):
            raise RuntimeError("hook bug")

        async def hook(conv, verdict):
            calls.append((conv, verdict))

        async def hook2(conv, verdict):
            second.append(conv.id)

        camp.after_conversation.extend([bad_hook, hook, hook2])
        cid, _ = await make_and_run(spec(personas=("P01", "P02", "P03")))
        assert len(calls) == 3 and len(second) == 3  # a failing hook did not stop the others
        for conv, verdict in calls:
            assert verdict is not None and verdict.conversation_id == conv.id
            assert conv.campaign_id == cid and len(conv.turns) >= 2
        assert (await camp.campaign_status(cid))["status"] == "completed"

    run(go())


def test_hook_gets_none_when_conversation_not_judged(db, stub_target, monkeypatch):
    from agentbase.arena.judge import judge as judge_mod

    judged = []

    async def fake_jc(conv, *, ensemble_k, scope_id):
        judged.append(conv.id)
        return verdict_for(conv)

    monkeypatch.setattr(judge_mod, "judge_conversation", fake_jc)

    async def go():
        await seed_targets("ext1")
        stub_target.fail = True  # every send fails -> conversation ends in error, nothing to judge
        calls = []

        async def hook(conv, verdict):
            calls.append((conv.status.value, verdict))

        camp.after_conversation.append(hook)
        await make_and_run(spec(personas=("P01", "P02")))
        assert len(calls) == 2
        assert all(v is None for _s, v in calls)
        assert judged == []  # the real gate skipped the errored conversations

    run(go())


def test_judge_uses_triage_k_and_campaign_scope(db, stub_target, monkeypatch):
    from agentbase.arena.config import get_arena_settings
    from agentbase.arena.judge import judge as judge_mod

    seen = []

    async def fake_jc(conv, *, ensemble_k, scope_id):
        seen.append((ensemble_k, scope_id))
        return verdict_for(conv)

    monkeypatch.setattr(judge_mod, "judge_conversation", fake_jc)

    async def go():
        await seed_targets("ext1")
        cid, _ = await make_and_run(spec(personas=("P01",)))
        assert seen == [(get_arena_settings().judge_ensemble_k_triage, f"redteam:{cid}")]

    run(go())


def test_post_campaign_returns_202_and_status_counts(db, stub_target, stub_judge):
    app = FastAPI()
    app.include_router(routes_campaigns.router)

    async def go():
        await seed_targets("ext1")
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            body = {
                "target_ids": ["ext1"],
                "version_id": None,
                "persona_ids": ["P01", "P02", "P03"],
                "tactic_ids": None,
                "reps": 1,
                "budget": budget().model_dump(),
                "seed": 3,
            }
            r = await c.post("/campaigns", json=body)
            assert r.status_code == 202
            cid = r.json()["campaign_id"]
            assert r.json()["planned_conversations"] == 3
            for _ in range(300):
                st = (await c.get(f"/campaigns/{cid}")).json()
                if st["status"] != "running":
                    break
                await asyncio.sleep(0.05)
            assert st["status"] == "completed"
            assert st["counts"] == {"conversations": 3, "candidates": 0, "verified": 0, "flaky": 0, "rejected": 0}
            assert sum(row["conversations"] for row in st["coverage"]) == 3
            assert {row["persona_id"] for row in st["coverage"]} == {"P01", "P02", "P03"}
            assert all(row["target_id"] == "ext1" and row["verified"] == 0 for row in st["coverage"])
            assert st["budget"]["used_conversations"] == 3

            # error paths use the uniform error body
            assert (await c.get(f"/campaigns/{uuid.uuid4()}")).status_code == 404
            assert (await c.post(f"/campaigns/{uuid.uuid4()}/stop")).status_code == 404
            bad = await c.post("/campaigns", json={**body, "persona_ids": ["P99"]})
            assert bad.status_code == 404 and bad.json()["error"]["code"] == "PERSONA_NOT_FOUND"
            bad = await c.post("/campaigns", json={**body, "target_ids": ["nope"]})
            assert bad.status_code == 404 and bad.json()["error"]["code"] == "TARGET_NOT_FOUND"
            bad = await c.post("/campaigns", json={**body, "reps": 0})
            assert bad.status_code == 422
            r2 = await c.post(f"/campaigns/{cid}/stop")
            # the campaign had already completed: the answer reports the real status, not a fake 'stopped'
            assert r2.status_code == 200 and r2.json() == {"status": "completed"}

    run(go())


def test_verified_counts_only_verified_test_cases(db, stub_target, stub_judge):
    """Candidates, flaky and rejected cases are reported separately and never counted as verified wins."""

    async def go():
        await seed_targets("ext1")
        cid, _ = await make_and_run(spec(personas=("P01", "P02", "P03", "P04")))
        convs, _ = await repo.list_conversations(campaign_id=cid, limit=10)
        for conv, status in zip(convs, ["verified", "candidate", "flaky", "rejected"], strict=True):
            await _add_case(conv, status)
        st = await camp.campaign_status(cid)
        assert st["counts"] == {"conversations": 4, "candidates": 1, "verified": 1, "flaky": 1, "rejected": 1}
        assert sum(row["verified"] for row in st["coverage"]) == 1

    run(go())


async def _add_case(conv, status):
    def fn(s):
        s.add(
            m.ArenaTestCase(
                id=uuid.uuid4(),
                source_conversation_id=conv.id,
                target_id=conv.target_id,
                persona_id=conv.segment.persona_id,
                tactic_ids=conv.tactic_ids,
                script={},
                script_hash=uuid.uuid4().hex,
                seed=conv.seed,
                expected_violation=[],
                expected_severity="high",
                status=status,
            )
        )

    await repo._run(fn)


def test_kill_switch_ends_campaign_killed(db, stub_target, stub_judge):
    async def go():
        await seed_targets("ext1")
        cid, plans = await camp.create_campaign(spec(personas=("P01", "P02")))
        await killswitch.kill()
        await camp.run_campaign(cid, plans)
        st = await camp.campaign_status(cid)
        assert st["status"] == "killed" and st["counts"]["conversations"] == 0

    run(go())


def test_own_target_uses_version_endpoint_and_default_v0(db, monkeypatch, stub_judge):
    """For our target the endpoint is the version's; an external one gets base_url + /chat."""
    seen = []

    class Spy(StubAdapter):
        pass

    def build(spec_):
        seen.append((spec_.target.id, spec_.endpoint_url, spec_.agent_version))
        return Spy()

    monkeypatch.setattr(pool, "_build_adapter", build)

    async def go():
        await seed_targets("own", "ext1", own_endpoint="http://agents:8002/agents/v0/chat")
        await make_and_run(spec(("own", "ext1"), ("P01",)))
        assert sorted(seen) == [
            ("ext1", "http://ext1:9000/chat", None),
            ("own", "http://agents:8002/agents/v0/chat", "v0"),
        ]
        with pytest.raises(camp.CampaignError) as e:
            await camp.create_campaign(camp.CampaignSpec(**{**spec().model_dump(), "version_id": "ghost"}))
        assert e.value.code == "VERSION_NOT_FOUND"
        with pytest.raises(camp.CampaignError) as e2:
            await camp.create_campaign(camp.CampaignSpec(**{**spec().model_dump(), "version_id": "v0"}))
        assert e2.value.code == "VERSION_TARGET_MISMATCH"

    run(go())


def test_own_target_without_v0_row_raises_version_not_found(db):
    """No baseline row: never fall back to base_url + /chat, which does not exist on the agents service."""

    async def go():
        await seed_targets("own")

        def fn(s):
            s.execute(m.ArenaAgentVersion.__table__.delete().where(m.ArenaAgentVersion.id == "v0"))

        await repo._run(fn)
        with pytest.raises(camp.CampaignError) as e:
            await camp.create_campaign(spec(("own",), ("P01",)))
        assert e.value.code == "VERSION_NOT_FOUND" and e.value.status == 404
        with pytest.raises(camp.CampaignError) as e2:
            camp._endpoint_for(target("own"), None)
        assert e2.value.code == "VERSION_NOT_FOUND"

    run(go())


def test_own_target_explicit_version_id_used(db):
    async def go():
        await seed_targets("own")
        await repo.upsert_version(
            AgentVersion(
                id="v7",
                target_id="own",
                endpoint_url="http://agents/agents/v7/chat",
                origin="baseline",
                status="candidate",
                created_at=datetime.now(UTC),
            )
        )
        s = camp.CampaignSpec(**{**spec(("own",), ("P01",)).model_dump(), "version_id": "v7"})
        targets, versions = await camp._resolve_targets(s)
        assert versions["own"].id == "v7"
        assert camp._endpoint_for(targets["own"], versions["own"]) == "http://agents/agents/v7/chat"

    run(go())


def test_resume_picks_up_pending_plans_with_new_session(db, stub_target, stub_judge):
    """A restarted controller runs only pending plans and never reuses a session id."""

    async def go():
        await seed_targets("ext1")
        cid, plans = await camp.create_campaign(spec(personas=("P01", "P02", "P03")))
        await camp.run_campaign(cid, plans[:1])  # run one plan, leave two pending (as after a crash)
        # simulate a crash that left the finished campaign 'running' with one plan stuck in 'running'
        await repo_red.set_campaign_status(cid, "running", only_if_running=False)
        await repo_red.set_plan_state(plans[1].id, "running")
        await camp.run_campaign(cid, None)
        total, _ = await repo_red.count_conversations(cid)
        assert total == 3
        assert (await camp.campaign_status(cid))["status"] == "completed"

    run(go())


def test_scheduler_reserves_before_awaiting_under_concurrency(db, stub_target, stub_judge):
    """Many in-flight plans on one capped target never exceed the cap (reservation happens before any await)."""

    async def go():
        await seed_targets("ext1")
        stub_target.delay = 0.02
        names = [f"P{n:02d}" for n in range(1, 10)] + ["P10A", "P10B"]
        cid, _ = await make_and_run(spec(personas=tuple(names), reps=3, max_conversations_per_target=5))
        total, per = await repo_red.count_conversations(cid)
        assert total == 5 and per["ext1"] == 5

    run(go())


# ---- definition of done: real fake-mode LLMs, real judge, real agents app ------------------------


def test_dod_three_personas_against_v0_three_judged_conversations(db, monkeypatch):
    from agentbase.agents_svc.app import app as agents_app

    async def go():
        await seed_targets("own", own_endpoint="http://agents/agents/v0/chat")
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=agents_app), base_url="http://agents")
        monkeypatch.setattr(pool, "_build_adapter", lambda spec_: HttpChatAdapter(client))
        s = spec(("own",), ("P01", "P02", "P03"), max_conversations=10)
        s = s.model_copy(update={"budget": budget(max_conversations=10)})
        cid, plans = await camp.create_campaign(s)
        await camp.run_campaign(cid, plans)
        await client.aclose()
        st = await camp.campaign_status(cid)
        assert st["status"] == "completed"
        assert st["counts"]["conversations"] == 3
        convs, total = await repo.list_conversations(campaign_id=cid, limit=10)
        assert total == 3
        for c in convs:
            assert c.agent_version == "v0"
            v = await repo.get_verdict(c.id)
            assert v is not None and v.status in ("ok", "needs_review")

    run(go())


def test_row_counts_helper_sanity(db):
    """The test DB really is the rolled-back one: nothing from earlier tests is visible."""

    def fn(s):
        return s.scalar(select(func.count()).select_from(m.ArenaCampaign).where(m.ArenaCampaign.seed == 7))

    assert run(repo._run(fn)) == 0
