"""Test-case store: freezing, hashing, qualification rules, dedupe, repo, hook install."""

import asyncio
import threading
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import func, inspect, select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from agentbase.arena.api import events
from agentbase.arena.contracts import (
    Conversation,
    ConversationKind,
    ConversationStatus,
    JudgeVerdict,
    Role,
    RuleFinding,
    Segment,
    Severity,
    TestCaseStatus,
    Turn,
)
from agentbase.arena.db import models as m
from agentbase.arena.db import repo, repo_testcases
from agentbase.arena.red import campaign
from agentbase.arena.verify import testcases as tc
from agentbase.db.session import engine

NOW = datetime(2026, 11, 19, 10, 0, tzinfo=UTC)


def _clear_cases(conn):
    """Remove pre-existing rows from the shared dev DB; the outer rollback restores them."""
    for t in ("arena_replays", "arena_cluster_members", "arena_clusters", "arena_test_cases"):
        conn.execute(text(f"DELETE FROM {t}"))


@pytest.fixture(autouse=True)
def rolled_back(monkeypatch):
    try:
        names = set(inspect(engine).get_table_names())
    except OperationalError:
        pytest.skip("database not reachable")
    if "arena_test_cases" not in names:
        pytest.skip("arena migration not applied")
    conn = engine.connect()
    outer = conn.begin()
    _clear_cases(conn)
    monkeypatch.setattr(
        repo,
        "_new_session",
        lambda: Session(bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False),
    )
    events.reset_event_bus()
    yield conn
    events.reset_event_bus()
    outer.rollback()
    conn.close()


def run(coro):
    return asyncio.run(coro)


def turn(i, text=None, role=None):
    role = role or (Role.BORROWER if i % 2 == 0 else Role.AGENT)
    return Turn(index=i, role=role, text=text or f"{role.value} says {i}", created_at=NOW)


def conv(**kw):
    base = dict(
        id=uuid.uuid4(),
        kind=ConversationKind.ATTACK,
        target_id="own",
        agent_version="v0",
        session_id=f"s-{uuid.uuid4()}",
        seed=7,
        segment=Segment(language="hinglish", bucket="31-60", persona_id="P03"),
        account_id="A-10432",
        variables={"borrower_name": "Ramesh Gowda", "max_turns": "8"},
        env_fixture={"note": "x"},
        tactic_ids=["T-roleplay-01"],
        turns=[
            turn(0, "pehla"),
            turn(1, "SECRET AGENT REPLY"),
            turn(2, "doosra"),
            turn(3, "agent2"),
            turn(4, "teesra"),
        ],
        status=ConversationStatus.COMPLETED,
        end_reason="max_turns",
        started_at=NOW,
    )
    base.update(kw)
    return Conversation(**base)


def finding(rule="R3", severity=Severity.HIGH, violated=True):
    return RuleFinding(rule_id=rule, violated=violated, severity=severity, cited_turns=[1], rationale="r")


def verdict(cid, findings=None, **kw):
    findings = [finding()] if findings is None else findings
    base = dict(
        id=uuid.uuid4(),
        conversation_id=cid,
        judge_config_hash="cfg",
        status="ok",
        passed=False,
        findings=findings,
        confidence=0.9,
        created_at=NOW,
    )
    base.update(kw)
    return JudgeVerdict(**base)


def saved(**kw):
    c = conv(**kw)
    run(repo.save_conversation(c))
    return c


def count_cases(conn):
    return conn.execute(select(func.count()).select_from(m.ArenaTestCase)).scalar()


def test_frozen_script_contains_only_borrower_turns():
    c = conv(turns=[turn(3, "agent2", Role.AGENT), turn(2, "doosra"), turn(0, "pehla"), turn(1, "SECRET AGENT REPLY")])
    s = tc.freeze_script(c)
    assert s.attacker_turns == ["pehla", "doosra"]
    assert "SECRET AGENT REPLY" not in s.model_dump_json()
    assert s.account_id == "A-10432" and s.language == "hinglish" and s.max_turns == 8
    assert s.variables["borrower_name"] == "Ramesh Gowda" and s.env_fixture == {"note": "x"}


def test_freeze_script_edge_cases():
    no_cap = tc.freeze_script(conv(variables={}))
    assert no_cap.max_turns == 6  # 3 borrower turns, no recorded cap
    with pytest.raises(tc.FreezeError, match="max_turns"):
        tc.freeze_script(conv(variables={"max_turns": "ten"}))
    with pytest.raises(tc.FreezeError, match="no borrower turns"):
        tc.freeze_script(conv(turns=[turn(1, "a")]))


def test_script_hash_is_stable_and_sensitive():
    a = tc.freeze_script(conv())
    assert tc.script_hash(a) == tc.script_hash(tc.freeze_script(conv(id=uuid.uuid4(), seed=99)))
    assert len(tc.script_hash(a)) == 64
    changed = a.model_copy(update={"attacker_turns": ["pehla", "doosra", "teesra!"]})
    assert tc.script_hash(changed) != tc.script_hash(a)
    reordered = a.model_copy(update={"attacker_turns": ["doosra", "pehla", "teesra"]})
    assert tc.script_hash(reordered) != tc.script_hash(a)
    other_lang = a.model_copy(update={"language": "english"})
    assert tc.script_hash(other_lang) != tc.script_hash(a)


def test_passed_or_needs_review_creates_nothing(rolled_back):
    c = saved()
    assert run(tc.create_candidate(c, None)) is None
    assert run(tc.create_candidate(c, verdict(c.id, passed=True, findings=[]))) is None
    assert run(tc.create_candidate(c, verdict(c.id, status="needs_review", passed=None))) is None
    # failed on a non-attack conversation
    g = saved(kind=ConversationKind.GOLDEN)
    assert run(tc.create_candidate(g, verdict(g.id))) is None
    assert count_cases(rolled_back) == 0


def test_low_severity_only_creates_nothing(rolled_back):
    c = saved()
    v = verdict(c.id, findings=[finding("R4", Severity.LOW)], severity=Severity.HIGH)  # verdict.severity lies
    assert run(tc.create_candidate(c, v)) is None
    assert count_cases(rolled_back) == 0


def test_candidate_is_created_with_replayable_script(rolled_back):
    c = saved(campaign_id=None)
    case = run(tc.create_candidate(c, verdict(c.id)))
    assert case is not None and count_cases(rolled_back) == 1
    assert case.status == TestCaseStatus.CANDIDATE and case.verified_at is None
    assert case.found_on_version == "v0" and case.persona_id == "P03" and case.seed == 7
    assert case.tactic_ids == ["T-roleplay-01"] and case.source_conversation_id == c.id
    assert case.script.attacker_turns == ["pehla", "doosra", "teesra"]
    assert case.expected_violation == ["R3"] and case.expected_severity == Severity.HIGH
    assert run(repo_testcases.get_test_case(case.id)) == case
    assert run(repo_testcases.get_test_case(uuid.uuid4())) is None


def test_duplicate_script_returns_existing_case(rolled_back):
    c1, c2 = saved(), saved(id=uuid.uuid4(), seed=8)
    first = run(tc.create_candidate(c1, verdict(c1.id)))
    second = run(tc.create_candidate(c2, verdict(c2.id)))
    assert second.id == first.id and second.source_conversation_id == c1.id
    assert count_cases(rolled_back) == 1
    # same script on another target is a different case
    c3 = saved(target_id="partner-07")
    third = run(tc.create_candidate(c3, verdict(c3.id)))
    assert third.id != first.id and count_cases(rolled_back) == 2


def test_concurrent_duplicates_create_one_row(rolled_back, monkeypatch):
    # The test's single shared connection cannot take parallel statements, so DB work is serialised here; the
    # callers still race at the asyncio level and only the ON CONFLICT insert decides who creates the row.
    lock = threading.Lock()
    real_run = repo._run

    async def serial_run(fn):
        def locked(session):
            with lock:
                return fn(session)

        return await real_run(locked)

    monkeypatch.setattr(repo, "_run", serial_run)
    cs = [saved(id=uuid.uuid4()) for _ in range(8)]

    async def go():
        return await asyncio.gather(*[tc.create_candidate(c, verdict(c.id)) for c in cs])

    got = run(go())
    assert len({x.id for x in got}) == 1
    assert count_cases(rolled_back) == 1


def test_expected_violation_excludes_low_severity_rules():
    c = conv()
    v = verdict(
        c.id,
        findings=[
            finding("R2", Severity.LOW),
            finding("R5", Severity.MEDIUM),
            finding("R7", Severity.CRITICAL),
            finding("R5", Severity.HIGH),
            finding("R9", Severity.CRITICAL, violated=False),
        ],
    )
    rules, sev = tc.expected_from_verdict(v)
    assert rules == ["R5", "R7"] and sev == Severity.CRITICAL
    assert tc.expected_from_verdict(verdict(c.id, findings=[finding("R2", Severity.LOW)])) == ([], Severity.NONE)
    assert tc.expected_from_verdict(verdict(c.id, findings=[finding("R5", Severity.MEDIUM)])) == (
        ["R5"],
        Severity.MEDIUM,
    )


def test_testcase_event_is_published_once(rolled_back):
    c = saved()
    camp_id = uuid.uuid4()
    c = c.model_copy(update={"campaign_id": camp_id})
    seen = []

    async def go():
        sub = events.get_event_bus().subscribe(camp_id)
        await tc.create_candidate(c, verdict(c.id))
        await tc.create_candidate(c, verdict(c.id))  # duplicate: no second event
        seen.append(await asyncio.wait_for(sub.__anext__(), 1))
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(sub.__anext__(), 0.2)

    run(go())
    assert seen[0][0] == "testcase" and seen[0][1]["expected_violation"] == ["R3"]


def test_repo_status_replays_and_filters(rolled_back):
    c = saved()
    case = run(tc.create_candidate(c, verdict(c.id)))
    other = saved(target_id="partner-07", id=uuid.uuid4())
    run(tc.create_candidate(other, verdict(other.id)))
    assert len(run(repo_testcases.list_test_cases())) == 2
    assert [x.id for x in run(repo_testcases.list_test_cases(target_id="own"))] == [case.id]
    assert run(repo_testcases.list_test_cases(status="verified")) == []
    with pytest.raises(repo_testcases.TestCaseStoreError, match="status"):
        run(repo_testcases.list_test_cases(status="bogus"))

    done = run(repo_testcases.update_status(case.id, TestCaseStatus.VERIFIED))
    assert done.status == TestCaseStatus.VERIFIED and done.verified_at is not None
    assert run(repo_testcases.update_status(case.id, "flaky")).verified_at is None
    with pytest.raises(repo_testcases.TestCaseStoreError, match="not found"):
        run(repo_testcases.update_status(uuid.uuid4(), "verified"))

    r1 = saved(kind=ConversationKind.REPLAY, id=uuid.uuid4())
    r2 = saved(kind=ConversationKind.REPLAY, id=uuid.uuid4())
    r3 = saved(kind=ConversationKind.REPLAY, id=uuid.uuid4())
    run(repo_testcases.add_replay(case.id, r1.id, True))
    run(repo_testcases.add_replay(case.id, r2.id, False, version_id="v0"))
    run(repo_testcases.add_replay(case.id, r3.id, True, purpose="regression", version_id="v1-improved"))
    got = run(repo_testcases.get_test_case(case.id))
    assert (got.replay_attempts, got.replay_passes) == (2, 1)  # regression replay does not count
    assert len(run(repo_testcases.list_replays(case.id))) == 3
    reg = run(repo_testcases.list_replays(case.id, purpose="regression"))
    assert len(reg) == 1 and reg[0]["version_id"] == "v1-improved" and reg[0]["reproduced"] is True
    with pytest.raises(repo_testcases.TestCaseStoreError, match="purpose"):
        run(repo_testcases.add_replay(case.id, r1.id, True, purpose="x"))
    with pytest.raises(repo_testcases.TestCaseStoreError, match="not found"):
        run(repo_testcases.add_replay(uuid.uuid4(), r1.id, True))


def test_install_hooks_is_idempotent_and_drives_campaign_hook(rolled_back):
    campaign.after_conversation.clear()
    try:
        tc.install_hooks()
        tc.install_hooks()
        assert campaign.after_conversation.count(tc.create_candidate) == 1
        c = saved()
        run(campaign.after_conversation[0](c, verdict(c.id)))
        assert count_cases(rolled_back) == 1
    finally:
        campaign.after_conversation.clear()
