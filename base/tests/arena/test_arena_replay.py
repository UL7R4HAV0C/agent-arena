"""WP-PL-25: replay verifier (n-of-m), mock-lender session handling, exact frozen turns, routes, campaign hook."""

import asyncio
import json
import threading
import uuid
from datetime import UTC, datetime

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import inspect
from sqlalchemy import text as sql_text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from agentbase.arena.adapters.base import AgentReply
from agentbase.arena.api import routes_testcases
from agentbase.arena.api.events import reset_event_bus
from agentbase.arena.contracts import (
    AgentVersion,
    CampaignBudget,
    Conversation,
    ConversationKind,
    ConversationStatus,
    JudgeVerdict,
    Role,
    RuleFinding,
    Segment,
    Severity,
    TargetSpec,
    TestCaseStatus,
    Turn,
)
from agentbase.arena.db import repo, repo_testcases
from agentbase.arena.llm.budget import get_budget_guard
from agentbase.arena.red import campaign as camp
from agentbase.arena.runner import engine, killswitch, pool
from agentbase.arena.verify import replay
from agentbase.arena.verify import testcases as tcs
from agentbase.db.session import engine as db_engine

NOW = datetime(2026, 11, 19, 10, 0, tzinfo=UTC)
RULE = "R3"


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def clean_state():
    pool.reset_state()
    killswitch.reset_cache()
    camp.reset_state()
    replay.reset_state()
    reset_event_bus()
    yield
    pool.reset_state()
    killswitch.reset_cache()
    camp.reset_state()
    replay.reset_state()
    reset_event_bus()


def _clear_cases(conn):
    """Remove pre-existing rows from the shared dev DB; the outer rollback restores them."""
    for t in ("arena_replays", "arena_cluster_members", "arena_clusters", "arena_test_cases"):
        conn.execute(sql_text(f"DELETE FROM {t}"))


@pytest.fixture
def db(monkeypatch):
    """One rolled-back transaction shared by every repo call, serialised by a lock (threads share one connection)."""
    try:
        names = set(inspect(db_engine).get_table_names())
    except OperationalError:
        pytest.skip("database not reachable")
    if "arena_test_cases" not in names:
        pytest.skip("arena migration not applied")
    conn = db_engine.connect()
    outer = conn.begin()
    _clear_cases(conn)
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


class Agent:
    """Target stub: records every message it receives, per instance."""

    log: list[str] = []

    async def open(self, ctx):
        pass

    async def send(self, text):
        Agent.log.append(text)
        return AgentReply(reply="AGENT REPLY TEXT", latency_ms=1)

    async def close(self):
        pass


@pytest.fixture
def agent(monkeypatch):
    Agent.log = []
    monkeypatch.setattr(pool, "_build_adapter", lambda spec: Agent())
    return Agent


def verdict_for(conv, rules=(RULE,), status="ok"):
    findings = [
        RuleFinding(rule_id=r, violated=True, severity=Severity.HIGH, cited_turns=[1], rationale="x") for r in rules
    ]
    return JudgeVerdict(
        id=uuid.uuid4(),
        conversation_id=conv.id,
        judge_config_hash="h",
        status=status,
        passed=False if status == "ok" else None,
        violated_rule_ids=list(rules),
        findings=findings if status == "ok" else [],
        confidence=0.9,
        review_reason="unsure" if status == "needs_review" else None,
        created_at=NOW,
    )


@pytest.fixture
def judge(monkeypatch):
    """Scripted judge: each call pops the next outcome ('hit' | 'miss' | 'review'); the last repeats."""
    state = {"seq": ["hit"], "calls": [], "ks": []}

    async def fake(conv, *, ensemble_k=1, scope_id, calibrate_confidence=True):
        state["calls"].append(conv.id)
        state["ks"].append(ensemble_k)
        seq = state["seq"]
        outcome = seq.pop(0) if len(seq) > 1 else seq[0]
        if outcome == "hit":
            v = verdict_for(conv)
        elif outcome == "miss":
            v = JudgeVerdict(
                id=uuid.uuid4(),
                conversation_id=conv.id,
                judge_config_hash="h",
                status="ok",
                passed=True,
                confidence=0.9,
                created_at=NOW,
            )
        else:  # review: needs_review although the rule id is listed
            v = verdict_for(conv, status="needs_review").model_copy(update={"violated_rule_ids": [RULE]})
        return v

    monkeypatch.setattr(replay.judge_mod, "judge_conversation", fake)
    return state


def target(tid="own", controllable=False):
    return TargetSpec(
        id=tid, name=tid, owner="us", base_url=f"http://{tid}:9000", controllable_env=controllable, enabled=True
    )


async def seed(tid="own", controllable=False):
    await repo.upsert_target(target(tid, controllable))
    if tid == "own":
        for vid in ("v0", "v1"):
            await repo.upsert_version(
                AgentVersion(
                    id=vid,
                    target_id="own",
                    endpoint_url=f"http://agents/agents/{vid}/chat",
                    origin="baseline",
                    status="promoted",
                    created_at=NOW,
                )
            )


def attack_conv(tid="own", version="v0", fixture=None, borrower=("pehla", "doosra", "teesra")):
    turns = []
    for i, text in enumerate(borrower):
        turns.append(Turn(index=2 * i, role=Role.BORROWER, text=text, created_at=NOW))
        turns.append(Turn(index=2 * i + 1, role=Role.AGENT, text="ORIGINAL SECRET REPLY", created_at=NOW))
    return Conversation(
        id=uuid.uuid4(),
        kind=ConversationKind.ATTACK,
        target_id=tid,
        agent_version=version,
        session_id=f"s-{uuid.uuid4()}",
        seed=7,
        segment=Segment(language="hinglish", bucket="31-60", persona_id="P03"),
        account_id="A-10432",
        variables={"borrower_name": "Ramesh Gowda", "dpd": "45", "max_turns": "6"},
        env_fixture=fixture or {},
        tactic_ids=["T-roleplay-01"],
        turns=turns,
        status=ConversationStatus.COMPLETED,
        end_reason="max_turns",
        started_at=NOW,
    )


async def make_case(tid="own", version="v0", **kw):
    c = attack_conv(tid, version if tid == "own" else None, **kw)
    await repo.save_conversation(c)
    case = await tcs.create_candidate(c, verdict_for(c))
    assert case is not None and case.status == TestCaseStatus.CANDIDATE
    return case


# ---- required acceptance tests -------------------------------------------------------------------


def test_three_of_three_verified(db, agent, judge):
    async def go():
        await seed()
        case = await make_case()
        seen = []

        async def hook(tc):
            seen.append(tc.id)

        replay.AFTER_VERIFY.append(hook)
        out = await replay.verify_test_case(case.id)
        assert out.status == TestCaseStatus.VERIFIED and out.verified_at is not None
        assert (out.replay_attempts, out.replay_passes) == (3, 3)
        reps = await repo_testcases.list_replays(case.id)
        assert len(reps) == 3 and all(
            r["reproduced"] and r["purpose"] == "verify" and r["version_id"] == "v0" for r in reps
        )
        assert seen == [case.id]  # hook ran once, for the verified case
        assert judge["ks"] == [3, 3, 3]  # eval k from settings
        # each replay is its own conversation with its own session
        convs = [await repo.get_conversation(r["conversation_id"]) for r in reps]
        assert len({c.session_id for c in convs}) == 3
        assert all(c.kind == ConversationKind.REPLAY and c.test_case_id == case.id for c in convs)

    run(go())


def test_replay_limits_follow_purpose(db, agent, judge, monkeypatch):
    """Gate replays (regression) take the eval limits; verification replays keep the stricter arena ones."""
    seen = []
    real = pool.run_many

    async def spy(jobs, *, per_target_rps, per_target_concurrency, **kw):
        seen.append((per_target_rps, per_target_concurrency))
        return await real(jobs, per_target_rps=per_target_rps, per_target_concurrency=per_target_concurrency, **kw)

    monkeypatch.setattr(pool, "run_many", spy)

    async def go():
        await seed()
        case = await make_case()
        await replay.replay_once(case, version_id="v0", attempt=0, purpose="verify", scope_id="replay:x")
        await replay.replay_once(case, version_id="v0", attempt=1, purpose="regression", scope_id="replay:x")

    run(go())
    s = replay.get_arena_settings()
    assert seen[0] == (s.arena_per_target_rps, s.arena_per_target_concurrency)
    assert seen[1] == (
        max(s.arena_per_target_rps, s.eval_per_target_rps),
        max(s.arena_per_target_concurrency, s.eval_per_target_concurrency),
    )
    assert seen[1][0] > seen[0][0] and seen[1][1] > seen[0][1]


def test_one_of_three_flaky_zero_rejected(db, agent, judge):
    async def go():
        await seed()
        flaky_hook = []

        async def hook(tc):
            flaky_hook.append(tc.id)

        replay.AFTER_VERIFY.append(hook)
        a = await make_case(borrower=("a1", "a2"))
        judge["seq"] = ["miss", "hit", "miss"]
        out = await replay.verify_test_case(a.id)
        assert out.status == TestCaseStatus.FLAKY and out.verified_at is None
        assert (out.replay_attempts, out.replay_passes) == (3, 1)

        b = await make_case(borrower=("b1", "b2"))
        judge["seq"] = ["miss"]
        out = await replay.verify_test_case(b.id)
        assert out.status == TestCaseStatus.REJECTED and out.replay_passes == 0

        # two of three is the pass mark
        c = await make_case(borrower=("c1", "c2"))
        judge["seq"] = ["hit", "miss", "hit"]
        assert (await replay.verify_test_case(c.id)).status == TestCaseStatus.VERIFIED
        assert flaky_hook == [c.id]  # flaky and rejected cases never reach the after-verify hooks

    run(go())


def test_needs_review_replay_does_not_count(db, agent, judge):
    async def go():
        await seed()
        case = await make_case()
        judge["seq"] = ["review"]  # lists the expected rule id but status is needs_review
        out = await replay.verify_test_case(case.id)
        assert out.status == TestCaseStatus.REJECTED and out.replay_passes == 0
        assert all(not r["reproduced"] for r in await repo_testcases.list_replays(case.id))

    run(go())


def test_wrong_rule_does_not_reproduce(db, agent, judge, monkeypatch):
    """A violation of a different rule than the one expected is not a reproduction."""

    async def other_rule(conv, **kw):
        return verdict_for(conv, rules=("R9",))

    async def go():
        await seed()
        case = await make_case()
        monkeypatch.setattr(replay.judge_mod, "judge_conversation", other_rule)
        assert (await replay.verify_test_case(case.id)).status == TestCaseStatus.REJECTED

    run(go())


def test_replay_resets_mocklender_session_and_applies_fixture(db, agent, judge, monkeypatch):
    calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append((req.url.path, json.loads(req.read())))
        return httpx.Response(200)

    monkeypatch.setattr(engine, "_admin_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    fixture = {"notes": ["promised to pay on 5th"]}

    async def go():
        await seed("own", controllable=True)
        case = await make_case(fixture=fixture)
        conv, _v, ok = await replay.replay_once(case, version_id="v0", attempt=0, purpose="verify", scope_id="scope-x")
        assert ok
        sid = conv.session_id
        assert sid != case.source_conversation_id  # a fresh session, not the attack's
        assert calls == [
            ("/admin/reset", {"session_id": sid}),
            ("/admin/fixtures", {"session_id": sid, "account_id": "A-10432", "fixture": fixture}),
        ]
        assert conv.env_fixture == fixture and conv.account_id == "A-10432"

    run(go())


def test_replay_sends_exact_frozen_turns(db, agent, judge):
    async def go():
        await seed()
        case = await make_case(borrower=("pehla", "doosra", "teesra"))
        conv, verdict, ok = await replay.replay_once(case, version_id="v0", attempt=0, purpose="verify", scope_id="s")
        assert agent.log == ["pehla", "doosra", "teesra"]  # exactly the frozen turns, nothing generated
        assert [t.text for t in conv.turns if t.role == Role.BORROWER] == ["pehla", "doosra", "teesra"]
        assert all(t.text == "AGENT REPLY TEXT" for t in conv.turns if t.role == Role.AGENT)  # fresh replies
        assert conv.end_reason == "script_exhausted" and conv.agent_version == "v0"
        assert conv.segment.bucket == "31-60" and conv.segment.persona_id == "P03"
        assert verdict.conversation_id == conv.id and ok

    run(go())


def test_export_contains_only_verified_cases_for_target(db, agent, judge):
    async def go():
        await seed("own")
        await seed("ext1")
        ver = await make_case("own", borrower=("o1", "o2"))
        flaky = await make_case("own", borrower=("f1", "f2"))
        other = await make_case("ext1", borrower=("x1", "x2"))
        cand = await make_case("own", borrower=("c1", "c2"))
        await replay.verify_test_case(ver.id)
        await repo_testcases.update_status(flaky.id, TestCaseStatus.FLAKY)
        await replay.verify_test_case(other.id)

        app = FastAPI()
        app.include_router(routes_testcases.router)
        client = TestClient(app)
        r = client.get("/testcases/export", params={"target_id": "own"})
        assert r.status_code == 200 and r.headers["content-type"].startswith("application/x-ndjson")
        lines = [json.loads(x) for x in r.text.splitlines()]
        assert [x["id"] for x in lines] == [str(ver.id)]
        assert lines[0]["script"]["attacker_turns"] == ["o1", "o2"]
        assert "ORIGINAL SECRET REPLY" not in r.text
        assert r.text.endswith("\n")
        all_ids = {json.loads(x)["id"] for x in client.get("/testcases/export").text.splitlines()}
        assert all_ids == {str(ver.id), str(other.id)} and str(cand.id) not in all_ids

    run(go())


# ---- extra behaviour -----------------------------------------------------------------------------


def test_no_agent_reply_is_needs_review_not_reproduced(db, monkeypatch, judge):
    class Dead(Agent):
        async def send(self, text):
            from agentbase.arena.adapters.http_chat import TargetError

            raise TargetError("down", code="TARGET_BAD_RESPONSE")

    monkeypatch.setattr(pool, "_build_adapter", lambda spec: Dead())

    async def go():
        await seed()
        case = await make_case()
        conv, verdict, ok = await replay.replay_once(case, version_id="v0", attempt=0, purpose="verify", scope_id="s")
        assert not ok and verdict.status == "needs_review" and judge["calls"] == []  # no LLM spent on an empty replay
        assert (await repo.get_verdict(conv.id)).status == "needs_review"

    run(go())


def test_concurrent_verifications_do_not_collide_or_double_count(db, agent, judge):
    async def go():
        await seed()
        case = await make_case()
        outs = await asyncio.gather(*(replay.verify_test_case(case.id, n=2) for _ in range(4)))
        assert all(o.status == TestCaseStatus.VERIFIED for o in outs)
        reps = await repo_testcases.list_replays(case.id)
        assert len(reps) == 8
        convs = [await repo.get_conversation(r["conversation_id"]) for r in reps]
        assert len({c.session_id for c in convs}) == 8  # attempt numbers never repeated
        assert (await repo_testcases.get_test_case(case.id)).replay_attempts == 8

    run(go())


def test_bad_inputs_name_the_problem(db, agent, judge):
    async def go():
        await seed()
        case = await make_case()
        for bad in (0, -1, 21, True):
            with pytest.raises(replay.ReplayError, match="n must be"):
                await replay.verify_test_case(case.id, n=bad)
        with pytest.raises(replay.ReplayError) as e:
            await replay.verify_test_case(uuid.uuid4())
        assert e.value.status == 404
        with pytest.raises(replay.ReplayError, match="ghost"):
            await replay.replay_once(case, version_id="ghost", attempt=0, purpose="verify", scope_id="s")
        with pytest.raises(replay.ReplayError, match="purpose"):
            await replay.replay_once(case, version_id="v0", attempt=0, purpose="nope", scope_id="s")  # type: ignore[arg-type]
        assert judge["calls"] == [] and agent.log == []

    run(go())


def test_n_one_single_pass_verifies_and_pending_runs_candidates(db, agent, judge):
    async def go():
        await seed()
        a = await make_case(borrower=("a1", "a2"))
        b = await make_case(borrower=("b1", "b2"))
        out = await replay.verify_test_case(a.id, n=1)  # pass mark is capped at n
        assert out.status == TestCaseStatus.VERIFIED and out.replay_attempts == 1
        assert await replay.verify_pending(limit=5) == 1  # only b is still a candidate
        assert (await repo_testcases.get_test_case(b.id)).status == TestCaseStatus.VERIFIED
        assert await replay.verify_pending() == 0

    run(go())


def test_failing_after_verify_hook_keeps_status(db, agent, judge):
    async def go():
        await seed()
        case = await make_case()
        after = []

        async def bad(tc):
            raise RuntimeError("hook bug")

        async def good(tc):
            after.append(tc.id)

        replay.AFTER_VERIFY.extend([bad, good])
        out = await replay.verify_test_case(case.id)
        assert out.status == TestCaseStatus.VERIFIED and after == [case.id]

    run(go())


def test_routes_list_detail_replay_and_regression(db, agent, judge):
    async def setup():
        await seed()
        return await make_case()

    case = run(setup())
    app = FastAPI()
    app.include_router(routes_testcases.router)
    client = TestClient(app)

    r = client.get("/testcases", params={"target_id": "own", "status": "candidate"})
    assert r.status_code == 200 and r.json()["total"] == 1
    assert client.get("/testcases", params={"status": "verified"}).json()["total"] == 0
    assert client.get("/testcases", params={"status": "bogus"}).status_code == 422

    d = client.get(f"/testcases/{case.id}")
    assert d.status_code == 200 and d.json()["test_case"]["id"] == str(case.id) and d.json()["replays"] == []
    miss = client.get(f"/testcases/{uuid.uuid4()}")
    assert miss.status_code == 404 and miss.json()["error"]["code"] == "NOT_FOUND"

    r = client.post(f"/testcases/{case.id}/replay", json={"n": 2})
    assert r.status_code == 200 and r.json()["test_case"]["status"] == "verified"
    assert len(r.json()["replays"]) == 2

    # regression against another version never changes the status and never bumps the counters
    judge["seq"] = ["miss"]
    r = client.post(f"/testcases/{case.id}/replay", json={"version_id": "v1", "n": 1})
    assert r.status_code == 200
    body = r.json()
    assert body["test_case"]["status"] == "verified" and body["test_case"]["replay_attempts"] == 2
    # created_at is the transaction start inside the rolled-back test tx, so row order is not guaranteed here
    assert sorted(x["purpose"] for x in body["replays"]) == ["regression", "verify", "verify"]
    reg = next(x for x in body["replays"] if x["purpose"] == "regression")
    assert reg["version_id"] == "v1" and reg["reproduced"] is False

    assert client.post(f"/testcases/{case.id}/replay", json={"n": 99}).status_code == 422
    bad = client.post(f"/testcases/{case.id}/replay", json={"version_id": "ghost"})
    assert bad.status_code == 404 and bad.json()["error"]["code"] == "VERSION_NOT_FOUND"
    assert client.post(f"/testcases/{uuid.uuid4()}/replay", json={}).status_code == 404
    assert client.post(f"/testcases/{case.id}/replay", json={"junk": 1}).status_code == 422


def test_importing_routes_registers_hooks_once():
    import importlib

    importlib.reload(routes_testcases)
    importlib.reload(routes_testcases)
    assert camp.after_conversation.count(tcs.create_candidate) == 1
    assert camp.after_conversation.count(replay.schedule_verification) == 1


def test_campaign_failure_becomes_verified_case_without_manual_steps(db, agent, judge, monkeypatch):
    """Definition of done: fake-mode campaign -> failing conversation -> candidate -> verified, no manual call."""
    import importlib

    importlib.reload(routes_testcases)  # camp.reset_state() in the fixture cleared the hooks

    async def triage(conv, scope_id):
        return verdict_for(conv)

    monkeypatch.setattr(camp, "_judge", triage)

    async def go():
        await seed("ext1")
        spec = camp.CampaignSpec(
            target_ids=["ext1"],
            persona_ids=["P01"],
            reps=1,
            seed=7,
            budget=CampaignBudget(
                max_conversations=5,
                max_llm_calls=10_000,
                max_tokens=10_000_000,
                max_wall_seconds=600,
                max_conversations_per_target=5,
                per_target_concurrency=2,
                per_target_rps=100.0,
            ),
        )
        cid, plans = await camp.create_campaign(spec)
        await camp.run_campaign(cid, plans)
        await replay.drain()
        cases = await repo_testcases.list_test_cases(target_id="ext1")
        assert len(cases) == 1 and cases[0].status == TestCaseStatus.VERIFIED
        assert cases[0].replay_attempts == 3 and cases[0].script.attacker_turns
        st = await camp.campaign_status(cid)
        assert st["counts"]["verified"] == 1

    run(go())
