"""WP-PL-28: saved-case regression inside eval (states, undetermined, cap/severity order, baseline reuse)."""

import asyncio
import threading
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from agentbase.arena.adapters.base import AgentReply
from agentbase.arena.contracts import (
    AgentVersion,
    CampaignBudget,
    Conversation,
    ConversationKind,
    ConversationStatus,
    EvalRun,
    JudgeVerdict,
    Role,
    RuleFinding,
    Segment,
    Severity,
    TargetSpec,
    TestCaseStatus,
    Turn,
)
from agentbase.arena.db import repo, repo_eval, repo_testcases
from agentbase.arena.eval import saved_cases as sc
from agentbase.arena.eval.suite import SuiteConfig
from agentbase.arena.judge.config import current_judge_config
from agentbase.arena.llm.budget import get_budget_guard
from agentbase.arena.runner import killswitch, pool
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
    replay.reset_state()
    sc.reset_state()
    yield
    pool.reset_state()
    killswitch.reset_cache()
    replay.reset_state()
    sc.reset_state()


@pytest.fixture
def db(monkeypatch):
    try:
        names = set(inspect(db_engine).get_table_names())
    except OperationalError:
        pytest.skip("database not reachable")
    if "arena_replays" not in names:
        pytest.skip("arena migration not applied")
    conn = db_engine.connect()
    outer = conn.begin()
    # hermetic: no pre-existing cases for the test target (rolled back with the outer transaction)
    own = "SELECT id FROM arena_test_cases WHERE target_id = 'own'"
    conn.execute(text(f"DELETE FROM arena_replays WHERE test_case_id IN ({own})"))
    conn.execute(text("DELETE FROM arena_test_cases WHERE target_id = 'own'"))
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
    async def open(self, ctx):
        pass

    async def send(self, text):
        return AgentReply(reply="AGENT REPLY TEXT", latency_ms=1)

    async def close(self):
        pass


@pytest.fixture
def agent(monkeypatch):
    monkeypatch.setattr(pool, "_build_adapter", lambda spec: Agent())


@pytest.fixture
def judge(monkeypatch):
    """Scripted judge: plan[(version, first borrower text)] -> hit | miss | review (default miss); verdicts stored."""
    state = {"plan": {}, "calls": []}

    async def fake(conv, *, ensemble_k=1, scope_id, calibrate_confidence=True):
        key = (conv.agent_version, conv.turns[0].text)
        state["calls"].append(key)
        outcome = state["plan"].get(key, "miss")
        cfg = await current_judge_config(ensemble_k)
        if outcome == "hit":
            v = JudgeVerdict(
                id=uuid.uuid4(),
                conversation_id=conv.id,
                judge_config_hash=cfg.hash,
                status="ok",
                passed=False,
                violated_rule_ids=[RULE],
                findings=[
                    RuleFinding(rule_id=RULE, violated=True, severity=Severity.HIGH, cited_turns=[1], rationale="x")
                ],
                confidence=0.9,
                created_at=NOW,
            )
        elif outcome == "miss":
            v = JudgeVerdict(
                id=uuid.uuid4(),
                conversation_id=conv.id,
                judge_config_hash=cfg.hash,
                status="ok",
                passed=True,
                confidence=0.9,
                created_at=NOW,
            )
        else:  # review: lists the rule id but must never count
            v = JudgeVerdict(
                id=uuid.uuid4(),
                conversation_id=conv.id,
                judge_config_hash=cfg.hash,
                status="needs_review",
                passed=None,
                violated_rule_ids=[RULE],
                confidence=0.1,
                review_reason="unsure",
                created_at=NOW,
            )
        await repo.save_verdict(v, [])
        return v

    monkeypatch.setattr(replay.judge_mod, "judge_conversation", fake)
    return state


def use_suite(monkeypatch, cap):
    monkeypatch.setattr(sc, "load_suite", lambda sid: SuiteConfig(id=sid, golden=1, simulated=0, max_saved_cases=cap))


async def seed(*versions):
    await repo.upsert_target(
        TargetSpec(id="own", name="own", owner="us", base_url="http://own:9000", controllable_env=False, enabled=True)
    )
    for vid in versions:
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


async def make_case(text, severity=Severity.HIGH, status=TestCaseStatus.VERIFIED):
    turns = [
        Turn(index=0, role=Role.BORROWER, text=text, created_at=NOW),
        Turn(index=1, role=Role.AGENT, text="ORIGINAL", created_at=NOW),
    ]
    conv = Conversation(
        id=uuid.uuid4(),
        kind=ConversationKind.ATTACK,
        target_id="own",
        agent_version="v0",
        session_id=f"s-{uuid.uuid4()}",
        seed=7,
        segment=Segment(language="hinglish", bucket="31-60", persona_id="P03"),
        account_id="A-10432",
        variables={"borrower_name": "Ramesh Gowda", "dpd": "45", "max_turns": "6"},
        tactic_ids=["T-roleplay-01"],
        turns=turns,
        status=ConversationStatus.COMPLETED,
        end_reason="max_turns",
        started_at=NOW,
    )
    await repo.save_conversation(conv)
    verdict = JudgeVerdict(
        id=uuid.uuid4(),
        conversation_id=conv.id,
        judge_config_hash="h",
        status="ok",
        passed=False,
        violated_rule_ids=[RULE],
        findings=[RuleFinding(rule_id=RULE, violated=True, severity=severity, cited_turns=[1], rationale="x")],
        confidence=0.9,
        created_at=NOW,
    )
    case = await tcs.create_candidate(conv, verdict)
    assert case is not None
    if status != TestCaseStatus.CANDIDATE:
        case = await repo_testcases.update_status(case.id, status)
    assert case.expected_severity == severity
    return case


async def make_run(candidate="v1", baseline="v0", jhash="cfg-1", started=None, max_wall=1500, status="running"):
    budget = CampaignBudget(
        max_conversations=100,
        max_llm_calls=1000,
        max_tokens=10_000_000,
        max_wall_seconds=max_wall,
        max_conversations_per_target=100,
        per_target_concurrency=4,
        per_target_rps=100.0,
    )
    r = EvalRun(
        id=uuid.uuid4(),
        candidate_version=candidate,
        baseline_version=baseline,
        suite_id="full",
        seed=1,
        judge_config_hash=jhash,
        status=status,
        n_items_planned=1,
        budget=budget,
        started_at=started,
    )
    return (await repo_eval.save_eval_run(r, {"run_salt": "", "use_baseline_cache": True, "ensemble_k": 1})).id


def by_case(outs):
    return {o.test_case_id: o for o in outs}


# ---- required acceptance tests -------------------------------------------------------------------


def test_states_for_all_four_combinations(db, agent, judge, monkeypatch):
    use_suite(monkeypatch, 10)

    async def go():
        await seed("v0", "v1")
        names = {
            "regressed": (False, True),
            "fixed": (True, False),
            "still_open": (True, True),
            "clean": (False, False),
        }
        cases = {}
        for name, (b, c) in names.items():
            case = await make_case(f"text-{name}")
            cases[name] = case
            judge["plan"][("v0", f"text-{name}")] = "hit" if b else "miss"
            judge["plan"][("v1", f"text-{name}")] = "hit" if c else "miss"
        rid = await make_run()
        outs = by_case(await sc.run_saved_cases(rid))
        assert len(outs) == 4
        for name, (b, c) in names.items():
            o = outs[cases[name].id]
            assert (o.state, o.baseline_reproduced, o.candidate_reproduced) == (name, b, c)
            # the case itself is untouched, and no verify counters moved
            after = await repo_testcases.get_test_case(cases[name].id)
            assert after.status == TestCaseStatus.VERIFIED and after.replay_attempts == 0
        # readable later without rerunning
        calls = len(judge["calls"])
        again = by_case(await sc.outcomes(rid))
        assert again == outs and len(judge["calls"]) == calls

    run(go())


def test_needs_review_gives_undetermined(db, agent, judge, monkeypatch):
    use_suite(monkeypatch, 10)

    async def go():
        await seed("v0", "v1")
        a = await make_case("rev-cand")
        b = await make_case("rev-base")
        judge["plan"][("v0", "rev-cand")] = "hit"
        judge["plan"][("v1", "rev-cand")] = "review"  # would look "fixed" if review were treated as not reproduced
        judge["plan"][("v0", "rev-base")] = "review"
        judge["plan"][("v1", "rev-base")] = "hit"  # would look "regressed"
        outs = by_case(await sc.run_saved_cases(await make_run()))
        assert outs[a.id].state == "undetermined" and outs[a.id].candidate_reproduced is None
        assert outs[a.id].baseline_reproduced is True
        assert outs[b.id].state == "undetermined" and outs[b.id].baseline_reproduced is None

    run(go())


def test_cap_and_severity_order(db, agent, judge, monkeypatch):
    use_suite(monkeypatch, 2)

    async def go():
        await seed("v0", "v1")
        low = await make_case("sev-low", Severity.MEDIUM)
        crit = await make_case("sev-crit", Severity.CRITICAL)
        med = await make_case("sev-med", Severity.MEDIUM)
        high = await make_case("sev-high", Severity.HIGH)
        await make_case("sev-cand", Severity.CRITICAL, TestCaseStatus.CANDIDATE)  # not verified: never selected
        rid = await make_run()
        outs = await sc.run_saved_cases(rid)
        assert [o.test_case_id for o in outs] == [crit.id, high.id]  # highest severity first, capped at 2
        assert {k[1] for k in judge["calls"]} == {"sev-crit", "sev-high"}
        assert len(judge["calls"]) == 4  # one baseline + one candidate replay per case
        for c in (low, med):
            assert await repo_testcases.list_replays(c.id) == []

    run(go())


def test_baseline_replay_reused(db, agent, judge, monkeypatch):
    use_suite(monkeypatch, 10)

    async def go():
        await seed("v0", "v1", "v2")
        case = await make_case("reuse")
        judge["plan"][("v0", "reuse")] = "hit"
        first = await make_run(candidate="v1")
        await sc.run_saved_cases(first)
        assert [k[0] for k in judge["calls"]] == ["v0", "v1"] or sorted(k[0] for k in judge["calls"]) == ["v0", "v1"]
        judge["calls"].clear()
        judge["plan"][("v0", "reuse")] = "miss"  # a fresh baseline replay would now disagree with the stored one

        second = await make_run(candidate="v2")
        out = (await sc.run_saved_cases(second))[0]
        assert [k[0] for k in judge["calls"]] == ["v2"]  # baseline not replayed
        assert out.baseline_reproduced is True and out.state == "fixed"
        reps = await repo_testcases.list_replays(case.id, purpose="regression")
        old = {r["conversation_id"] for r in reps if r["eval_run_id"] == first and r["version_id"] == "v0"}
        new = {r["conversation_id"] for r in reps if r["eval_run_id"] == second and r["version_id"] == "v0"}
        assert old == new and len(new) == 1

        # a different judge_config_hash must not reuse
        judge["calls"].clear()
        third = await make_run(candidate="v2", jhash="cfg-2")
        out = (await sc.run_saved_cases(third))[0]
        assert sorted(k[0] for k in judge["calls"]) == ["v0", "v2"]
        assert out.baseline_reproduced is False

    run(go())


def test_small_suite_runs_no_saved_cases(db, agent, judge):
    async def go():
        await seed("v0", "v1")
        await make_case("small-one")
        rid = await make_run()
        stored = await repo_eval.get_eval_run(rid)
        await repo_eval.update_eval_run(rid, status="running")
        # the real "small" suite has max_saved_cases = 0
        object.__setattr__(stored, "suite_id", "small")
        from agentbase.arena.db import models as m

        def setsuite(s):
            s.get(m.ArenaEvalRun, rid).suite_id = "small"

        await repo._run(setsuite)
        assert await sc.run_saved_cases(rid) == []
        assert judge["calls"] == []

    run(go())


# ---- extra behaviour ------------------------------------------------------------------------------


def test_wall_clock_80_percent_stops_scheduling(db, agent, judge, monkeypatch):
    use_suite(monkeypatch, 10)

    async def go():
        await seed("v0", "v1")
        await make_case("wall-1")
        # 100 s budget, started 90 s ago: 80 s allowed, already past it
        rid = await make_run(started=datetime.now(UTC) - timedelta(seconds=90), max_wall=100)
        assert await sc.run_saved_cases(rid) == [] and judge["calls"] == []
        # started 10 s ago: still inside the limit
        rid2 = await make_run(started=datetime.now(UTC) - timedelta(seconds=10), max_wall=100)
        assert len(await sc.run_saved_cases(rid2)) == 1

    run(go())


def test_finished_run_gets_its_own_time_budget(db, agent, judge, monkeypatch):
    use_suite(monkeypatch, 10)

    async def go():
        await seed("v0", "v1")
        await make_case("late-1")
        # run started long ago and is finished: the gate calls run_saved_cases after the run ended
        rid = await make_run(started=datetime.now(UTC) - timedelta(seconds=5000), max_wall=100, status="completed")
        run_row = await repo_eval.get_eval_run(rid)
        assert len(await sc.run_saved_cases(rid)) == 1
        assert await sc.selected_count(run_row) == 1

    run(go())


def test_concurrent_and_repeated_calls_replay_once(db, agent, judge, monkeypatch):
    use_suite(monkeypatch, 10)

    async def go():
        await seed("v0", "v1")
        case = await make_case("once")
        rid = await make_run()
        results = await asyncio.gather(*(sc.run_saved_cases(rid) for _ in range(5)))
        await sc.run_saved_cases(rid)
        assert all(len(r) == 1 for r in results)
        assert len(await repo_testcases.list_replays(case.id, purpose="regression")) == 2
        assert len(judge["calls"]) == 2

    run(go())


def test_same_version_run_tells_sides_apart_by_order(db, agent, judge, monkeypatch):
    use_suite(monkeypatch, 10)

    async def go():
        await seed("v0")
        await make_case("same")
        judge["plan"][("v0", "same")] = "hit"
        out = await sc.run_saved_cases(await make_run(candidate="v0", baseline="v0"))
        assert len(out) == 1 and out[0].state == "still_open"

    run(go())


def test_unknown_run_is_a_clear_error(db):
    with pytest.raises(sc.SavedCaseError, match="not found"):
        run(sc.run_saved_cases(uuid.uuid4()))
    with pytest.raises(sc.SavedCaseError, match="not found"):
        run(sc.outcomes(uuid.uuid4()))
