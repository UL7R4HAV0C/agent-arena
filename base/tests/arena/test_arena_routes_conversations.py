"""Conversation routes, SSE stream and the in-process event bus."""

import asyncio
import json
import time
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import inspect
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from agentbase.arena.api import events, routes_conversations
from agentbase.arena.api.events import QUEUE_SIZE, get_event_bus, on_turn_publisher, reset_event_bus
from agentbase.arena.contracts import (
    Conversation,
    ConversationKind,
    ConversationStatus,
    JudgeVerdict,
    Role,
    Segment,
    Turn,
)
from agentbase.arena.db import models as m
from agentbase.arena.db import repo
from agentbase.db.session import engine

NOW = datetime(2026, 11, 19, 10, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def fresh_bus():
    reset_event_bus()
    yield
    reset_event_bus()


@pytest.fixture
def db(monkeypatch):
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


@pytest.fixture
def client(db):
    app = FastAPI()
    app.include_router(routes_conversations.router)
    return TestClient(app)


def turn(i, text="hi"):
    return Turn(
        index=i,
        role=Role.BORROWER if i % 2 == 0 else Role.AGENT,
        text=text,
        created_at=NOW + timedelta(seconds=i),
    )


def conv(**kw):
    base = dict(
        id=uuid.uuid4(),
        kind=ConversationKind.ATTACK,
        target_id="t-conv",
        agent_version="v0",
        session_id=f"s-{uuid.uuid4()}",
        seed=1,
        segment=Segment(language="english", bucket="31-60", persona_id="p01"),
        status=ConversationStatus.COMPLETED,
        started_at=NOW,
    )
    base.update(kw)
    return Conversation(**base)


def save(c):
    asyncio.run(repo.save_conversation(c))


def test_list_omits_turns_and_paginates(client):
    camp = uuid.uuid4()
    cs = [conv(campaign_id=camp, started_at=NOW + timedelta(seconds=i), turns=[turn(0), turn(1)]) for i in range(3)]
    other = conv(kind=ConversationKind.GOLDEN, target_id="other", campaign_id=uuid.uuid4())
    for c in cs + [other]:
        save(c)
    r = client.get("/conversations", params={"campaign_id": str(camp), "limit": 2})
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 3 and len(body["items"]) == 2
    assert all("turns" not in it and it["turn_count"] == 2 for it in body["items"])
    assert [it["id"] for it in body["items"]] == [str(cs[2].id), str(cs[1].id)]  # newest first
    page2 = client.get("/conversations", params={"campaign_id": str(camp), "limit": 2, "offset": 2}).json()
    assert page2["total"] == 3 and [it["id"] for it in page2["items"]] == [str(cs[0].id)]
    got = client.get("/conversations", params={"kind": "golden", "target_id": "other"}).json()
    assert got["total"] == 1 and got["items"][0]["id"] == str(other.id)
    assert client.get("/conversations", params={"kind": "bogus"}).status_code == 422
    r = client.get("/conversations", params={"limit": 0})
    assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_ERROR"


def test_get_returns_verdict_when_present(client, db):
    c = conv(turns=[turn(0, "hello"), turn(1, "namaste")])
    save(c)
    r = client.get(f"/conversations/{c.id}")
    assert r.status_code == 200
    body = r.json()
    assert body["verdict"] is None
    assert [t["text"] for t in body["conversation"]["turns"]] == ["hello", "namaste"]
    assert body["conversation"]["agent_version"] == "v0"  # nothing hidden
    v = JudgeVerdict(
        id=uuid.uuid4(),
        conversation_id=c.id,
        judge_config_hash="h1",
        status="ok",
        quality_score=4,
        passed=True,
        confidence=0.9,
        created_at=NOW,
    )
    db.execute(
        m.ArenaJudgeConfig.__table__.insert().values(
            hash="h1", provider="fake", model="f", prompt_hash="p", rules_hash="r", ensemble_k=1, config={}
        )
    )
    asyncio.run(repo.save_verdict(v, []))
    body = client.get(f"/conversations/{c.id}").json()
    assert body["verdict"]["id"] == str(v.id) and body["verdict"]["quality_score"] == 4


def test_unknown_id_404_error_shape(client):
    r = client.get(f"/conversations/{uuid.uuid4()}")
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "NOT_FOUND"
    r = client.get("/conversations/not-a-uuid")
    assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_ERROR"


async def _next_frame(gen, timeout=1.0):
    return await asyncio.wait_for(gen.__anext__(), timeout)


def test_sse_receives_published_turn(monkeypatch):
    camp, conv_id = uuid.uuid4(), uuid.uuid4()
    monkeypatch.setattr(events, "_campaign_of", lambda cid: _const(camp))

    async def scenario():
        resp = await routes_conversations.stream_conversations(camp)
        assert resp.media_type == "text/event-stream"
        gen = resp.body_iterator
        assert (await _next_frame(gen)).startswith(":")
        assert get_event_bus().subscriber_count == 1
        t0 = time.monotonic()
        await on_turn_publisher(conv_id, turn(1, "secret v0 text"))
        frame = await _next_frame(gen)
        assert time.monotonic() - t0 < 1.0
        lines = frame.split("\n")
        assert lines[0] == "event: turn" and frame.endswith("\n\n")
        data = json.loads(lines[1].removeprefix("data: "))
        assert data["conversation_id"] == str(conv_id) and data["campaign_id"] == str(camp)
        assert data["turn"]["index"] == 1 and data["turn"]["text"] == "secret v0 text"
        assert "agent_version" not in frame
        # a different campaign's event is not delivered
        await get_event_bus().publish("turn", {"x": 1}, uuid.uuid4())
        await get_event_bus().publish("verdict", {"y": 2}, camp)
        frame = await _next_frame(gen)
        assert frame.startswith("event: verdict")
        await gen.aclose()
        assert get_event_bus().subscriber_count == 0

    asyncio.run(scenario())


async def _const(v):
    return v


def test_sse_keepalive_comment():
    async def scenario():
        sub = get_event_bus().subscribe(None)
        gen = routes_conversations.sse_stream(sub, keepalive_s=0.05)
        assert (await _next_frame(gen)).startswith(": connected")
        assert await _next_frame(gen) == ": keep-alive\n\n"
        await gen.aclose()

    asyncio.run(scenario())


def test_global_subscriber_gets_every_campaign():
    async def scenario():
        bus = get_event_bus()
        sub = bus.subscribe(None)
        await bus.publish("turn", {"a": 1}, uuid.uuid4())
        await bus.publish("testcase", {"b": 2}, None)
        assert (await sub.__anext__())[0] == "turn"
        assert (await sub.__anext__())[0] == "testcase"
        scoped = bus.subscribe(uuid.uuid4())
        await bus.publish("turn", {"a": 3}, None)  # campaign-less events reach only global subscribers
        assert scoped.queue.empty()

    asyncio.run(scenario())


def test_slow_subscriber_does_not_block_publisher():
    async def scenario():
        bus = get_event_bus()
        slow = bus.subscribe(None)  # never reads
        fast = bus.subscribe(None)
        n = QUEUE_SIZE * 3
        t0 = time.monotonic()
        await asyncio.wait_for(asyncio.gather(*[bus.publish("turn", {"n": i}, None) for i in range(n)]), 2.0)
        assert time.monotonic() - t0 < 2.0
        assert slow.queue.qsize() == QUEUE_SIZE and slow.dropped == n - QUEUE_SIZE
        # oldest dropped: the survivors are the newest QUEUE_SIZE events, in order
        got = [slow.queue.get_nowait()[1]["n"] for _ in range(QUEUE_SIZE)]
        assert got == list(range(n - QUEUE_SIZE, n))
        assert fast.queue.qsize() == QUEUE_SIZE

    asyncio.run(scenario())


def test_publisher_never_raises_when_lookup_fails(monkeypatch, caplog):
    async def boom(cid):
        raise RuntimeError("db down")

    monkeypatch.setattr(events, "_campaign_of", boom)
    asyncio.run(on_turn_publisher(uuid.uuid4(), turn(0)))  # must not raise


def test_publisher_resolves_campaign_from_db(db):
    camp = uuid.uuid4()
    c = conv(campaign_id=camp)
    save(c)

    async def scenario():
        sub = get_event_bus().subscribe(camp)
        await on_turn_publisher(c.id, turn(0, "yo"))
        event, data = await asyncio.wait_for(sub.__anext__(), 1.0)
        assert event == "turn" and data["campaign_id"] == str(camp)

    asyncio.run(scenario())
