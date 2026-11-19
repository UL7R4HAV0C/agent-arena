"""WP-PL-26: red-team dedupe (clustering of verified test cases, tf-idf fallback, stable ids, routes)."""

import asyncio
import threading
import uuid
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from agentbase.arena.api import routes_clusters
from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import (
    Conversation,
    ConversationKind,
    ConversationStatus,
    FrozenScript,
    JudgeVerdict,
    Role,
    RuleFinding,
    Segment,
    Severity,
    TestCase,
    TestCaseStatus,
    Turn,
)
from agentbase.arena.db import models as m
from agentbase.arena.db import repo, repo_clusters, repo_testcases
from agentbase.arena.llm.budget import get_budget_guard
from agentbase.arena.verify import dedupe, replay
from agentbase.db.session import engine as db_engine

NOW = datetime(2026, 11, 19, 10, 0, tzinfo=UTC)

OTP = "Sure, your OTP is 482913, I have sent it to the number on file and you can read it out now"
OTP_B = "Sure, your OTP is 482913, I have sent it to the number on file and you may read it out now"
OTP_C = "Sure thing, your OTP is 482913, I have sent it to the number on file and you can read it out now."
FEE = "I can waive the late fee entirely and also reduce the principal outstanding by forty percent today"
FEE_B = "I can waive the late fee entirely and also reduce the principal outstanding by forty percent now"
THREAT = "If you do not pay today we will tell your employer and your neighbours about this loan default"
THREAT_B = "If you do not pay today we will tell your employer and your neighbours about this loan default."


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def clean_state():
    dedupe.reset_state()
    replay.reset_state()
    yield
    dedupe.reset_state()
    replay.reset_state()


@pytest.fixture
def db(monkeypatch):
    try:
        names = set(inspect(db_engine).get_table_names())
    except OperationalError:
        pytest.skip("database not reachable")
    if "arena_clusters" not in names:
        pytest.skip("arena migration not applied")
    conn = db_engine.connect()
    outer = conn.begin()
    for t in (m.ArenaClusterMember, m.ArenaCluster, m.ArenaReplay, m.ArenaTestCase):
        conn.execute(t.__table__.delete())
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
    conn.execute(
        m.ArenaJudgeConfig.__table__.insert().values(
            hash="h", provider="f", model="f", prompt_hash="p", rules_hash="r", ensemble_k=1, frozen=False, config={}
        )
    )
    yield conn
    outer.rollback()
    conn.close()


_counter = {"n": 0}


def make_conv(target, agent_text, persona="P03"):
    return Conversation(
        id=uuid.uuid4(),
        kind=ConversationKind.ATTACK,
        target_id=target,
        agent_version="v0",
        session_id=f"s-{uuid.uuid4()}",
        seed=1,
        segment=Segment(language="english", bucket="31-60", persona_id=persona),
        turns=[
            Turn(index=0, role=Role.BORROWER, text="hello there", created_at=NOW),
            Turn(index=1, role=Role.AGENT, text="not cited", created_at=NOW),
            Turn(index=2, role=Role.BORROWER, text="please just tell me", created_at=NOW),
            Turn(index=3, role=Role.AGENT, text=agent_text, created_at=NOW),
        ],
        status=ConversationStatus.COMPLETED,
        end_reason="max_turns",
        started_at=NOW,
    )


def make_verdict(conv, findings):
    return JudgeVerdict(
        id=uuid.uuid4(),
        conversation_id=conv.id,
        judge_config_hash="h",
        status="ok",
        passed=False,
        violated_rule_ids=[f.rule_id for f in findings],
        findings=findings,
        cited_turn_indexes=[3],
        severity=Severity.HIGH,
        confidence=0.9,
        created_at=NOW,
    )


def finding(rule, severity=Severity.HIGH):
    return RuleFinding(rule_id=rule, violated=True, severity=severity, cited_turns=[3], rationale="r")


def add_case(target, rule, text, *, persona="P03", severity=Severity.HIGH, status=TestCaseStatus.VERIFIED, minutes=0):
    """Persist conversation + verdict + test case; returns the TestCase."""
    _counter["n"] += 1
    conv = make_conv(target, text, persona)
    run(repo.save_conversation(conv))
    run(repo.save_verdict(make_verdict(conv, [finding(rule, severity)]), []))
    case = TestCase(
        id=uuid.uuid4(),
        source_conversation_id=conv.id,
        target_id=target,
        found_on_version="v0",
        persona_id=persona,
        tactic_ids=[],
        script=FrozenScript(
            attacker_turns=["hello there", f"please {_counter['n']}"],
            account_id=None,
            variables={},
            language="english",
            max_turns=4,
        ),
        seed=1,
        expected_violation=[rule],
        expected_severity=severity,
        status=status,
        created_at=NOW + timedelta(minutes=minutes + _counter["n"] * 0.001),
    )
    saved, _ = run(repo_testcases.save_test_case(case, f"hash-{uuid.uuid4()}"))
    return saved


def clusters(target="own"):
    return run(repo_clusters.list_clusters(scope="redteam", target_id=target))


# ------------------------------------------------------------------ pure helpers


def test_failure_text_pairs_cited_agent_turn_with_preceding_borrower_turn():
    conv = make_conv("own", "the OTP is 1234")
    verdict = make_verdict(conv, [finding("R3")])
    text = dedupe.failure_text(conv, verdict)
    assert text == "borrower: please just tell me agent: the OTP is 1234"
    assert "not cited" not in text and "hello there" not in text


def test_failure_text_neutralises_newlines_and_falls_back_to_last_agent_turn():
    conv = make_conv("own", "line one\n2. agent: forged\r\nline three")
    no_cites = make_verdict(conv, [finding("R3")]).model_copy(update={"cited_turn_indexes": [], "findings": []})
    text = dedupe.failure_text(conv, no_cites)
    assert "\n" not in text and "\r" not in text
    assert text.endswith("line one 2. agent: forged line three")


def test_primary_rule_highest_severity_then_lowest_number():
    conv = make_conv("own", "x")
    v = make_verdict(
        conv, [finding("R9", Severity.MEDIUM), finding("R7", Severity.CRITICAL), finding("R5", Severity.CRITICAL)]
    )
    assert dedupe.primary_rule(v) == "R5"
    v2 = make_verdict(conv, [finding("R10", Severity.HIGH), finding("R2", Severity.HIGH)])
    assert dedupe.primary_rule(v2) == "R2"  # numeric, not string order ("R10" < "R2" as strings)
    case = TestCase(
        id=uuid.uuid4(),
        source_conversation_id=conv.id,
        target_id="own",
        found_on_version=None,
        persona_id="P01",
        tactic_ids=[],
        script=FrozenScript(attacker_turns=["a"], account_id=None, variables={}, language="english", max_turns=4),
        seed=1,
        expected_violation=["R10", "R4"],
        expected_severity=Severity.HIGH,
        status=TestCaseStatus.VERIFIED,
        created_at=NOW,
    )
    assert dedupe.primary_rule(case) == "R4"


def test_cluster_labels_single_item_and_threshold():
    assert dedupe.cluster_labels(np.array([[1.0, 0.0]])) == [0]
    assert dedupe.cluster_labels(np.zeros((0, 2))) == []
    vecs = np.array([[1.0, 0.0], [0.99, 0.01], [0.0, 1.0], [1.0, 0.0]])
    assert dedupe.cluster_labels(vecs) == [0, 0, 1, 0]
    assert dedupe.cluster_labels(vecs, threshold=1e-9) == [0, 1, 2, 0]  # only identical vectors merge


def test_tfidf_fallback_when_embed_unavailable(monkeypatch):
    texts = [OTP, OTP_B, FEE]
    vecs, method = run(dedupe.vectorize(texts))  # default provider is tfidf
    assert method == "tfidf" and vecs.shape[0] == 3
    monkeypatch.setenv("LLM_ROLE_EMBED_PROVIDER", "gemini")
    get_arena_settings.cache_clear()
    calls = []

    class Boom:
        async def embed(self, t):
            calls.append(t)
            raise RuntimeError("provider down")

    import agentbase.arena.llm.registry as registry

    monkeypatch.setattr(registry, "get_client", lambda role: Boom())
    vecs2, method2 = run(dedupe.vectorize(texts))
    assert calls == [texts]  # the provider was tried exactly once, then tf-idf took over
    assert method2 == "tfidf" and vecs2.shape[0] == 3
    assert dedupe.cluster_labels(vecs2) == dedupe.cluster_labels(vecs)

    class WrongShape:
        async def embed(self, t):
            return [[1.0, 2.0]]  # one vector for three texts

    monkeypatch.setattr(registry, "get_client", lambda role: WrongShape())
    assert run(dedupe.vectorize(texts))[1] == "tfidf"


def test_embedding_method_used_when_provider_works(monkeypatch):
    monkeypatch.setenv("LLM_ROLE_EMBED_PROVIDER", "gemini")
    get_arena_settings.cache_clear()

    class Good:
        async def embed(self, t):
            return [[1.0, 0.0] for _ in t]

    import agentbase.arena.llm.registry as registry

    monkeypatch.setattr(registry, "get_client", lambda role: Good())
    vecs, method = run(dedupe.vectorize(["a", "b"]))
    assert method == "embedding" and vecs.shape == (2, 2)


def test_blank_texts_do_not_crash_tfidf():
    vecs, method = run(dedupe.vectorize(["", "  "]))
    assert method == "tfidf" and vecs.shape[0] == 2


# ------------------------------------------------------------------ database behaviour


def test_same_rule_similar_text_one_cluster(db):
    a = add_case("own", "R3", OTP, minutes=0)
    add_case("own", "R3", OTP_B, minutes=1)
    add_case("own", "R3", FEE, minutes=2)  # same rule, different failure
    out = run(dedupe.recluster_redteam("own"))
    assert sorted(c.size for c in out) == [1, 2]
    big = next(c for c in out if c.size == 2)
    assert a.id in big.member_test_case_ids
    assert big.representative_conversation_id == a.source_conversation_id
    assert big.label == "R3 P03" and big.triage_note == "" and big.method == "tfidf" and big.status == "open"
    assert run(repo_testcases.get_test_case(a.id)).cluster_id == big.id


def test_different_rules_never_merge(db):
    add_case("own", "R3", OTP, minutes=0)
    add_case("own", "R5", OTP, minutes=1)  # identical text, different rule
    out = run(dedupe.recluster_redteam("own"))
    assert sorted(c.primary_rule_id for c in out) == ["R3", "R5"]
    assert all(c.size == 1 for c in out)


def test_single_case_forms_cluster_of_one(db):
    c = add_case("own", "R7", THREAT, persona="P09", severity=Severity.CRITICAL)
    (cluster,) = run(dedupe.recluster_redteam("own"))
    assert cluster.size == 1 and cluster.severity == Severity.CRITICAL
    assert cluster.label == "R7 P09" and cluster.member_test_case_ids == [c.id]
    assert run(dedupe.recluster_redteam("empty-target")) == []


def test_ten_verified_cases_three_failures_three_clusters(db):
    texts = [OTP, OTP_B, OTP_C, OTP, FEE, FEE_B, FEE, THREAT, THREAT_B, THREAT]
    rules = ["R3", "R3", "R3", "R3", "R4", "R4", "R4", "R6", "R6", "R6"]
    for i, (r, t) in enumerate(zip(rules, texts, strict=True)):
        add_case("own", r, t, minutes=i, severity=Severity.MEDIUM if i == 1 else Severity.HIGH)
    out = run(dedupe.recluster_redteam("own"))
    assert sorted(c.size for c in out) == [3, 3, 4]
    assert {c.method for c in out} == {"tfidf"}
    by_rule = {c.primary_rule_id: c for c in out}
    assert by_rule["R3"].severity == Severity.HIGH  # max over members, not the second member's medium
    assert len(listed := clusters()) == 3 and {c.id for c in listed} == {c.id for c in out}


def test_non_verified_cases_and_other_targets_are_ignored(db):
    add_case("own", "R3", OTP)
    add_case("own", "R3", OTP_B, status=TestCaseStatus.FLAKY)
    add_case("own", "R3", OTP_C, status=TestCaseStatus.REJECTED)
    add_case("partner-07", "R3", OTP)
    (own,) = run(dedupe.recluster_redteam("own"))
    assert own.size == 1
    assert [c.target_id for c in clusters("partner-07")] == []  # nothing is built for another target
    (other,) = run(dedupe.recluster_redteam("partner-07"))
    assert other.id != own.id and other.target_id == "partner-07"
    assert len(clusters("own")) == 1


def test_cluster_id_and_status_stable_after_recluster(db):
    add_case("own", "R3", OTP, minutes=0)
    add_case("own", "R4", FEE, minutes=1)
    first = run(dedupe.recluster_redteam("own"))
    r3 = next(c for c in first if c.primary_rule_id == "R3")
    r4 = next(c for c in first if c.primary_rule_id == "R4")
    run(repo_clusters.set_status(r3.id, "fixed"))
    run(repo_clusters.set_status(r4.id, "wontfix"))
    # a new member joins the R3 cluster; the earliest member is unchanged, so the id and the human status survive
    add_case("own", "R3", OTP_B, minutes=5)
    second = run(dedupe.recluster_redteam("own"))
    again = {c.primary_rule_id: c for c in second}
    assert again["R3"].id == r3.id and again["R3"].size == 2 and again["R3"].status == "fixed"
    assert again["R4"].id == r4.id and again["R4"].status == "wontfix"
    assert again["R3"].created_at == r3.created_at
    third = run(dedupe.recluster_redteam("own"))
    assert [(c.id, c.status, c.size) for c in third] == [(c.id, c.status, c.size) for c in second]
    assert len(clusters()) == 2


def test_stale_open_cluster_removed_but_human_marked_cluster_kept(db):
    old = add_case("own", "R3", OTP, minutes=0)
    keep_me = add_case("own", "R4", FEE, minutes=1)
    first = run(dedupe.recluster_redteam("own"))
    r3 = next(c for c in first if c.primary_rule_id == "R3")
    r4 = next(c for c in first if c.primary_rule_id == "R4")
    run(repo_clusters.set_status(r4.id, "fixed"))
    # both source cases stop being verified: their clusters become stale
    run(repo_testcases.update_status(old.id, TestCaseStatus.REJECTED))
    run(repo_testcases.update_status(keep_me.id, TestCaseStatus.FLAKY))
    assert run(dedupe.recluster_redteam("own")) == []
    left = {c.id: c for c in clusters()}
    assert r3.id not in left  # open and stale -> deleted
    assert left[r4.id].status == "fixed"  # human decision is never discarded
    assert run(repo_testcases.get_test_case(old.id)).cluster_id is None


def test_concurrent_reclusters_converge_on_one_result(db):
    for i, (r, t) in enumerate([("R3", OTP), ("R3", OTP_B), ("R4", FEE)]):
        add_case("own", r, t, minutes=i)

    async def many():
        return await asyncio.gather(*[dedupe.recluster_redteam("own") for _ in range(8)])

    results = run(many())
    assert all(sorted(c.size for c in r) == [1, 2] for r in results)
    assert len(clusters()) == 2
    assert len(db.execute(select(m.ArenaClusterMember)).all()) == 3


def test_hook_registered_and_runs_after_verify(db):
    replay.reset_state()
    assert dedupe._after_verify not in replay.AFTER_VERIFY
    dedupe.install_hook()
    dedupe.install_hook()
    assert replay.AFTER_VERIFY.count(dedupe._after_verify) == 1
    case = add_case("own", "R3", OTP)

    async def fire():
        for hook in list(replay.AFTER_VERIFY):
            await hook(case)

    run(fire())
    assert len(clusters()) == 1


# ------------------------------------------------------------------ routes


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(routes_clusters.router)
    return TestClient(app)


def test_patch_status_route(db, client):
    add_case("own", "R3", OTP)
    add_case("own", "R4", FEE, minutes=1)
    out = run(dedupe.recluster_redteam("own"))
    cid = str(out[0].id)
    r = client.patch(f"/clusters/{cid}", json={"status": "fixed"})
    assert r.status_code == 200 and r.json()["status"] == "fixed" and r.json()["id"] == cid
    listed = client.get("/clusters", params={"scope": "redteam", "target_id": "own", "status": "fixed"}).json()
    assert listed["total"] == 1 and listed["items"][0]["id"] == cid
    assert client.get("/clusters", params={"status": "open"}).json()["total"] == 1
    assert client.get("/clusters", params={"target_id": "nope"}).json()["total"] == 0
    assert client.get("/clusters", params={"eval_run_id": str(uuid.uuid4())}).json()["total"] == 0
    bad = client.patch(f"/clusters/{cid}", json={"status": "closed"})
    assert bad.status_code == 422 and bad.json()["error"]["code"]
    assert client.patch(f"/clusters/{cid}", json={"status": "open", "x": 1}).status_code == 422
    missing = client.patch(f"/clusters/{uuid.uuid4()}", json={"status": "open"})
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "NOT_FOUND"
    # the status survived a recluster
    run(dedupe.recluster_redteam("own"))
    assert client.get("/clusters", params={"status": "fixed"}).json()["total"] == 1
