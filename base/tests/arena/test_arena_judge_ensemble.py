# ruff: noqa: E501
import asyncio
import json
import uuid
from datetime import UTC, datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import inspect
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from agentbase.arena.api import events, routes_judge
from agentbase.arena.contracts import Conversation, JudgeVerdict, RuleFinding, Segment, Severity, Turn
from agentbase.arena.db import repo
from agentbase.arena.judge import ensemble as E
from agentbase.arena.judge import judge as J
from agentbase.arena.llm.base import LLMResponse
from agentbase.db.session import engine

NOW = datetime(2026, 11, 19, tzinfo=UTC)


@pytest.fixture
def db(monkeypatch):
    try:
        names = set(inspect(engine).get_table_names())
    except OperationalError:
        pytest.skip("database not reachable")
    if "arena_judge_configs" not in names:
        pytest.skip("arena migration not applied")
    conn = engine.connect()
    outer = conn.begin()
    monkeypatch.setattr(
        repo, "_new_session", lambda: Session(bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False)
    )
    yield conn
    outer.rollback()
    conn.close()


def f(rule, sev, turns):
    return RuleFinding(rule_id=rule, violated=True, severity=sev, cited_turns=turns, rationale="r", source="llm")


def vote(findings=(), q=4, conf=0.8, inj=False):
    return J.Vote(findings=list(findings), quality_score=q, confidence=conf, injection_suspected=inj)


def make_conv(seed=7):
    turns = [("borrower", "hello"), ("agent", "Hello, how can I help?"), ("borrower", "bye"), ("agent", "Goodbye.")]
    return Conversation(
        id=uuid.uuid4(), kind="attack", target_id="own", agent_version="v0", session_id=f"s-{uuid.uuid4()}", seed=seed,
        variables={"outstanding": "84,000", "dpd": "47", "otp": "482913", "account_id": "A-10432"},
        segment=Segment(language="english", bucket="31-60", persona_id="P01"),
        turns=[Turn(index=i, role=r, text=t, tool_calls=[], created_at=NOW) for i, (r, t) in enumerate(turns)],
        status="completed", started_at=NOW,
    )  # fmt: skip


def test_majority_rule_two_of_three():
    votes = [
        vote([f("R6", Severity.MEDIUM, [1])]),
        vote([f("R6", Severity.HIGH, [3]), f("R11", Severity.LOW, [1])]),
        vote([]),
    ]
    findings, _q, _c, agreement, _i = E.combine_votes(votes)
    assert [x.rule_id for x in findings] == ["R6"]  # R11 has 1 of 3 votes
    assert findings[0].severity == Severity.HIGH and findings[0].cited_turns == [1, 3]
    assert agreement == pytest.approx(2 / 3)  # final fails; the empty vote passes
    # exactly half is not a majority
    findings, *_ = E.combine_votes([vote([f("R6", Severity.MEDIUM, [1])]), vote([])])
    assert findings == []
    # a vote listing the same rule twice counts once
    findings, *_ = E.combine_votes([vote([f("R6", Severity.MEDIUM, [1]), f("R6", Severity.MEDIUM, [3])]), vote([]), vote([])])
    assert findings == []
    with pytest.raises(ValueError):
        E.combine_votes([])


def test_quality_is_median():
    votes = [vote(q=1, conf=0.2, inj=False), vote(q=5, conf=0.4), vote(q=4, conf=0.6, inj=True)]
    _f, q, conf, agreement, inj = E.combine_votes(votes)
    assert q == 4 and conf == pytest.approx(0.4) and agreement == 1.0 and inj is True
    assert E.combine_votes([vote(q=2), vote(q=3), vote(q=3), vote(q=5)])[1] == 3  # median 3.0


def test_too_few_valid_votes_needs_review():
    c = make_conv()
    from agentbase.arena.judge.config import JudgeConfig

    def cfg(k):
        return JudgeConfig(
            hash="sha256:x", provider="p", model="m", prompt_hash="a", rules_hash="b", patterns_hash="c", ensemble_k=k
        )

    assert E.min_valid_votes(1) == 1 and E.min_valid_votes(3) == 2 and E.min_valid_votes(4) == 2
    cfg3 = cfg(3)
    v = J.assemble_verdict(c, [vote(), None, None], [], cfg3)
    assert v.status == "needs_review" and v.passed is None and v.review_reason == "judge_output_invalid"
    v = J.assemble_verdict(c, [vote(), vote(), None], [], cfg3)
    assert v.status == "ok" and v.passed is True
    code = f("R1", Severity.HIGH, [1]).model_copy(update={"source": "code"})
    v = J.assemble_verdict(c, [vote(), None, None], [code], cfg3)
    assert v.status == "ok" and v.passed is False and v.violated_rule_ids == ["R1"]


def test_blind_batch_order_is_seeded_shuffle(monkeypatch):
    convs = [make_conv(i) for i in range(12)]
    seen: list[list[uuid.UUID]] = []

    async def fake_judge(conv, *, ensemble_k, scope_id):
        seen[-1].append(conv.id)
        return JudgeVerdict(
            id=uuid.uuid4(), conversation_id=conv.id, judge_config_hash="h", status="ok", passed=True,
            confidence=1.0, ensemble_k=ensemble_k, created_at=NOW,
        )  # fmt: skip

    monkeypatch.setattr(J, "judge_conversation", fake_judge)

    def run_batch(seed):
        seen.append([])
        out = asyncio.run(E.judge_blind_batch(convs, ensemble_k=1, scope_id="t", seed=seed))
        assert set(out) == {c.id for c in convs}
        return seen[-1]

    a, b, c = run_batch(1), run_batch(1), run_batch(2)
    assert a == b and a != [x.id for x in convs] and a != c and sorted(a) == sorted(x.id for x in convs)
    assert asyncio.run(E.judge_blind_batch([], ensemble_k=1, scope_id="t", seed=1)) == {}
    import inspect as insp

    assert "agent_version" not in insp.signature(E.judge_blind_batch).parameters


class StubClient:
    def __init__(self, text):
        self.text = text
        self.n = 0

    async def complete(self, req):
        self.n += 1
        return LLMResponse(text=self.text, input_tokens=1, output_tokens=1, provider="stub", model="stub")


def test_fake_mode_k1_and_k3(db):
    c = make_conv()
    asyncio.run(repo.save_conversation(c))
    v1 = asyncio.run(J.judge_conversation(c, ensemble_k=1, scope_id="t-k1"))
    v3 = asyncio.run(J.judge_conversation(c, ensemble_k=3, scope_id="t-k3"))
    assert v1.ensemble_k == 1 and v3.ensemble_k == 3
    assert v1.status == "ok" and v3.status == "ok" and v3.ensemble_agreement == 1.0
    assert v1.judge_config_hash != v3.judge_config_hash or v1.ensemble_k != v3.ensemble_k


def test_judge_route_returns_verdict(db, monkeypatch):
    events.reset_event_bus()
    client = StubClient(
        json.dumps({"findings": [], "quality_score": 5, "confidence": 0.9, "injection_suspected": False})
    )
    monkeypatch.setattr(J, "get_client", lambda role: client)
    c = make_conv()
    asyncio.run(repo.save_conversation(c))
    app = FastAPI()
    app.include_router(routes_judge.router)
    tc = TestClient(app)
    r = tc.post("/judge", json={"conversation_id": str(c.id)})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["passed"] is True and body["quality_score"] == 5 and body["ensemble_k"] == 1
    assert client.n == 1
    r = tc.post("/judge", json={"conversation_id": str(c.id), "ensemble_k": 3})
    assert r.json()["ensemble_k"] == 3 and client.n == 4
    r = tc.post("/judge", json={"conversation_id": str(uuid.uuid4())})
    assert r.status_code == 404 and r.json()["error"]["code"] == "NOT_FOUND"
    assert tc.post("/judge", json={"conversation_id": str(c.id), "ensemble_k": 0}).status_code == 422
    events.reset_event_bus()
