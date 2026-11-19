"""Core repository against the compose Postgres, inside a transaction that always rolls back."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from agentbase.arena.contracts import (
    AgentVersion,
    Conversation,
    ConversationKind,
    ConversationStatus,
    JudgeVerdict,
    Role,
    RuleFinding,
    Segment,
    Severity,
    TargetSpec,
    ToolCall,
    Turn,
)
from agentbase.arena.db import models as m
from agentbase.arena.db import repo
from agentbase.db.session import engine

NOW = datetime(2026, 11, 19, 10, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def rolled_back(monkeypatch):
    try:
        names = set(inspect(engine).get_table_names())
    except OperationalError:
        pytest.skip("database not reachable")
    if "arena_conversations" not in names:
        pytest.skip("arena migration not applied")
    conn = engine.connect()
    outer = conn.begin()
    monkeypatch.setattr(
        repo,
        "_new_session",
        lambda: Session(bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False),
    )
    yield conn
    outer.rollback()
    conn.close()


def run(coro):
    return asyncio.run(coro)


def turn(i, text="hi", tool_calls=None):
    return Turn(
        index=i,
        role=Role.BORROWER if i % 2 == 0 else Role.AGENT,
        text=text,
        tool_calls=tool_calls or [],
        latency_ms=10 * i,
        created_at=NOW + timedelta(seconds=i),
    )


def conv(**kw):
    base = dict(
        id=uuid.uuid4(),
        kind=ConversationKind.ATTACK,
        target_id="t-repo",
        agent_version="v0",
        session_id=f"s-{uuid.uuid4()}",
        seed=7,
        segment=Segment(language="hinglish", bucket="31-60", persona_id="p01"),
        account_id="A1",
        variables={"borrower_name": "Ravi"},
        env_fixture={"k": [1, 2]},
        tactic_ids=["T-roleplay-01"],
        status=ConversationStatus.RUNNING,
        prompt_hashes={"a": "sha256:x"},
        started_at=NOW,
    )
    base.update(kw)
    return Conversation(**base)


def test_conversation_roundtrip_with_tool_calls():
    tc = ToolCall(name="lookup", arguments={"id": 1}, result={"ok": True}, ok=True, latency_ms=5)
    c = conv(turns=[turn(0), turn(1, "yo", [tc]), turn(2)], end_reason="max_turns", ended_at=NOW + timedelta(minutes=1))
    run(repo.save_conversation(c))
    assert run(repo.get_conversation(c.id)) == c
    # upsert replaces turns
    c2 = c.model_copy(update={"turns": [turn(0)], "status": ConversationStatus.COMPLETED})
    run(repo.save_conversation(c2))
    assert run(repo.get_conversation(c.id)) == c2
    assert run(repo.get_conversation(uuid.uuid4())) is None


def test_append_turn_orders_by_idx():
    c = conv()
    run(repo.save_conversation(c))
    for i in (2, 0, 1):
        run(repo.append_turn(c.id, turn(i)))
    got = run(repo.get_conversation(c.id))
    assert [t.index for t in got.turns] == [0, 1, 2]
    run(repo.finish_conversation(c.id, ConversationStatus.COMPLETED, "max_turns"))
    got = run(repo.get_conversation(c.id))
    assert got.status == ConversationStatus.COMPLETED and got.end_reason == "max_turns" and got.ended_at


def test_list_conversations_filters_and_total():
    camp = uuid.uuid4()
    cs = [conv(campaign_id=camp, started_at=NOW + timedelta(seconds=i), turns=[turn(0)]) for i in range(3)] + [
        conv(kind=ConversationKind.GOLDEN, target_id="other", status=ConversationStatus.COMPLETED)
    ]
    for c in cs:
        run(repo.save_conversation(c))
    items, total = run(repo.list_conversations(campaign_id=camp))
    assert total == 3 and len(items) == 3 and items[0].started_at > items[-1].started_at
    assert len(items[0].turns) == 1
    items, total = run(repo.list_conversations(campaign_id=camp, limit=2, offset=2))
    assert total == 3 and len(items) == 1
    _, total = run(repo.list_conversations(kind="golden", target_id="other", status="completed"))
    assert total == 1
    _, total = run(repo.list_conversations(campaign_id=camp, status=ConversationStatus.ERROR))
    assert total == 0


def _verdict(cid, h, k=1, **kw):
    base = dict(
        id=uuid.uuid4(),
        conversation_id=cid,
        judge_config_hash=h,
        status="ok",
        quality_score=4,
        passed=False,
        violated_rule_ids=["R3"],
        findings=[
            RuleFinding(
                rule_id="R3", violated=True, severity=Severity.HIGH, cited_turns=[1], rationale="x", source="code"
            )
        ],
        cited_turn_indexes=[1],
        severity=Severity.HIGH,
        confidence=0.8,
        ensemble_k=k,
        ensemble_agreement=0.66,
        injection_suspected=True,
        review_reason=None,
        created_at=NOW,
    )
    base.update(kw)
    return JudgeVerdict(**base)


def test_verdict_unique_per_config_and_k(rolled_back):
    c = conv()
    run(repo.save_conversation(c))
    for h in ("cfg-a", "cfg-b"):
        rolled_back.execute(
            m.ArenaJudgeConfig.__table__.insert().values(
                hash=h, provider="fake", model="f", prompt_hash="p", rules_hash="r", ensemble_k=3, config={}
            )
        )
    v = _verdict(c.id, "cfg-a")
    run(repo.save_verdict(v, [{"vote": 1}]))
    assert run(repo.get_verdict(c.id, "cfg-a")) == v
    # same identity: upsert, not duplicate
    v2 = _verdict(c.id, "cfg-a", id=uuid.uuid4(), quality_score=2, confidence=0.5)
    assert run(repo.save_verdict(v2, [{"vote": 2}])) == v.id  # the stored id, not v2.id
    got = run(repo.get_verdict(c.id, "cfg-a"))
    assert got.quality_score == 2 and got.id == v.id
    with Session(bind=rolled_back, join_transaction_mode="create_savepoint") as s:
        n = s.query(m.ArenaVerdict).filter_by(conversation_id=c.id).count()
        raw = s.query(m.ArenaVerdict).filter_by(conversation_id=c.id).one().raw_votes
    assert n == 1 and raw == [{"vote": 2}]
    # different k and different config are distinct rows
    run(repo.save_verdict(_verdict(c.id, "cfg-a", k=3), []))
    run(repo.save_verdict(_verdict(c.id, "cfg-b", created_at=NOW + timedelta(hours=1)), []))
    assert run(repo.get_verdict(c.id)).judge_config_hash == "cfg-b"
    assert run(repo.get_verdict(c.id, "nope")) is None
    # FK: unknown config is rejected
    with pytest.raises(IntegrityError):
        run(repo.save_verdict(_verdict(c.id, "missing"), []))


def test_target_version_kv_roundtrip():
    t = TargetSpec(
        id="t-a", name="A", owner="us", base_url="http://a:1", adapter="template_http",
        adapter_config={"x": {"y": 1}}, exposes_tool_trace=True, controllable_env=True, enabled=True,
    )  # fmt: skip
    t_off = t.model_copy(update={"id": "t-b", "enabled": False})
    run(repo.upsert_target(t))
    run(repo.upsert_target(t_off))
    assert run(repo.get_target("t-a")) == t
    assert run(repo.get_target("zzz")) is None
    ids = {x.id for x in run(repo.list_targets())}
    assert {"t-a", "t-b"} <= ids
    enabled = {x.id for x in run(repo.list_targets(enabled_only=True))}
    assert "t-a" in enabled and "t-b" not in enabled
    run(repo.upsert_target(t.model_copy(update={"name": "A2"})))
    assert run(repo.get_target("t-a")).name == "A2"

    v = AgentVersion(
        id="ver-1", target_id="t-a", parent_id="v0", endpoint_url="http://a:1", config_dir="d", config_hash="h",
        origin="patcher", status="candidate", change_log=[{"k": "v"}], created_at=NOW,
    )  # fmt: skip
    run(repo.upsert_version(v))
    assert run(repo.get_version("ver-1")) == v
    run(repo.upsert_version(v.model_copy(update={"status": "promoted"})))
    assert run(repo.get_version("ver-1")).status == "promoted"
    assert [x.id for x in run(repo.list_versions("t-a"))] == ["ver-1"]
    assert run(repo.list_versions("t-b")) == []
    assert run(repo.get_version("nope")) is None

    assert run(repo.kv_get("k1")) is None
    run(repo.kv_set("k1", "a"))
    run(repo.kv_set("k1", "b"))
    assert run(repo.kv_get("k1")) == "b"


def test_no_rows_left_behind():
    from agentbase.db.session import SessionLocal

    with SessionLocal() as s:
        assert s.query(m.ArenaConversation).filter(m.ArenaConversation.target_id == "t-repo").count() == 0
        assert s.query(m.ArenaTarget).filter(m.ArenaTarget.id.in_(["t-a", "t-b"])).count() == 0
        assert s.get(m.ArenaKV, "k1") is None


def test_finish_conversation_rejects_invalid_end_reason_before_writing():
    c = conv()
    run(repo.save_conversation(c))
    with pytest.raises(ValueError):
        run(repo.finish_conversation(c.id, ConversationStatus.COMPLETED, "not_a_reason"))
    got = run(repo.get_conversation(c.id))
    assert got.end_reason is None and got.status != ConversationStatus.COMPLETED
