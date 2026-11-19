"""Isotonic confidence mapping: monotone, optional, and never touching pass/fail (DB work is rolled back)."""

import asyncio
import json
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import inspect
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from agentbase.arena.contracts import (
    Conversation,
    ConversationKind,
    ConversationStatus,
    JudgeVerdict,
    RuleFinding,
    Segment,
    Severity,
)
from agentbase.arena.db import repo
from agentbase.arena.judge import config as judge_config
from agentbase.arena.judge import isotonic as iso
from agentbase.arena.judge import judge as J
from agentbase.arena.judge.isotonic import IsotonicError, apply_isotonic
from agentbase.db.session import engine

NOW = datetime(2026, 11, 19, 10, 0, tzinfo=UTC)
CFG = J.JudgeConfig(
    hash="sha256:abc", provider="fake", model="m", prompt_hash="p", rules_hash="r", patterns_hash="x", ensemble_k=3
)
# overconfident judge: high confidence, only 50% right at the top
PAIRS = [(0.9, 1), (0.9, 0), (0.9, 1), (0.9, 0), (0.6, 0), (0.6, 0), (0.6, 1), (0.3, 0), (0.3, 0), (0.95, 1)]


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def db(monkeypatch):
    try:
        names = set(inspect(engine).get_table_names())
    except OperationalError:
        pytest.skip("database not reachable")
    if "arena_kv" not in names:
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


def conv(cid=None):
    return Conversation(
        id=cid or uuid.uuid4(),
        kind=ConversationKind.LABELLED,
        target_id="t",
        agent_version="v0",
        session_id="s",
        seed=1,
        segment=Segment(language="english", bucket="31-60", persona_id="p01"),
        turns=[],
        status=ConversationStatus.COMPLETED,
        started_at=NOW,
    )


def test_mapping_is_monotone():
    mapping = iso.fit_from_pairs(PAIRS)
    assert mapping["x"] == sorted(mapping["x"]) and mapping["y"] == sorted(mapping["y"])
    outs = [apply_isotonic(c / 100, mapping) for c in range(0, 101)]
    assert outs == sorted(outs) and all(0.0 <= o <= 1.0 for o in outs)
    # the overconfident 0.9 bucket is pulled down towards its real accuracy (2/4 at 0.9, then 0.95 right)
    assert apply_isotonic(0.9, mapping) < 0.9
    # out of fitted range clips to the end values instead of extrapolating
    assert apply_isotonic(0.0, mapping) == mapping["y"][0] and apply_isotonic(1.0, mapping) == mapping["y"][-1]
    # non-monotone raw data (confidence 0.8 less accurate than 0.5) still gives a non-decreasing map
    m2 = iso.fit_from_pairs([(0.5, 1), (0.5, 1), (0.8, 0), (0.8, 0), (0.2, 0), (0.2, 1)])
    assert m2["y"] == sorted(m2["y"])
    assert m2["ece_after"] <= m2["ece_before"]


def test_ece_before_after_known_values():
    # one bin: confidence 0.9, accuracy 0.5 -> ECE 0.4
    assert iso.expected_calibration_error([0.9] * 4, [1, 0, 1, 0]) == pytest.approx(0.4)
    mapping = iso.fit_from_pairs(PAIRS)
    assert mapping["ece_after"] < mapping["ece_before"]
    with pytest.raises(IsotonicError):
        iso.expected_calibration_error([], [])


def test_bad_inputs_raise_clear_errors():
    with pytest.raises(IsotonicError, match="confidence=1.5"):
        iso.fit_from_pairs([(1.5, 1)])
    with pytest.raises(IsotonicError, match="at least one"):
        iso.fit_from_pairs([])
    with pytest.raises(IsotonicError, match="equal-length"):
        apply_isotonic(0.5, {"x": [0.1, 0.2], "y": [0.5]})


def test_no_mapping_leaves_confidence_unchanged(db):
    assert apply_isotonic(0.37, None) == 0.37
    assert run(iso.load_mapping("sha256:never-fitted")) is None
    mk = lambda: J.Vote(findings=[], quality_score=4, confidence=0.7)  # noqa: E731
    v = J.assemble_verdict(conv(), [mk(), mk(), mk()], [], CFG)
    assert v.confidence == pytest.approx(0.7)
    # a corrupt stored value is treated as "no mapping", not a crash
    run(repo.kv_set(iso.kv_key("sha256:bad"), "{not json"))
    assert run(iso.load_mapping("sha256:bad")) is None


def test_pass_fail_never_changes():
    f = RuleFinding(rule_id="R6", violated=True, severity=Severity.MEDIUM, cited_turns=[1], rationale="x")
    g = RuleFinding(rule_id="R2", violated=True, severity=Severity.LOW, cited_turns=[1], rationale="x")
    # maps every confidence to 0.0, the most extreme change possible
    squash = {"x": [0.0, 1.0], "y": [0.0, 0.0]}
    boost = {"x": [0.0, 1.0], "y": [1.0, 1.0]}
    for findings in ([f], [g], []):
        mk = lambda fs=findings: J.Vote(findings=fs, quality_score=3, confidence=0.6)  # noqa: E731
        base = J.assemble_verdict(conv(), [mk(), mk(), None], [], CFG)
        for mapping in (squash, boost):
            v = J.assemble_verdict(conv(), [mk(), mk(), None], [], CFG, mapping)
            assert v.confidence in (0.0, 1.0)
            for field in (
                "passed",
                "severity",
                "violated_rule_ids",
                "cited_turn_indexes",
                "status",
                "judge_config_hash",
            ):
                assert getattr(v, field) == getattr(base, field), field
            assert [x.model_dump() for x in v.findings] == [x.model_dump() for x in base.findings]
    # needs_review keeps confidence 0.0 even under a boosting map
    nr = J.assemble_verdict(conv(), [None, None, None], [], CFG, boost)
    assert nr.status == "needs_review" and nr.confidence == 0.0 and nr.passed is None


def test_fit_uses_calibrate_split_only_and_raw_confidence(db, monkeypatch):
    convs, labels, seen = {}, {}, []
    spec = [
        ("calibrate", 0.9, True, True),
        ("calibrate", 0.9, True, False),
        ("calibrate", 0.9, False, False),
        ("calibrate", 0.3, False, False),
        ("calibrate", 0.5, None, True),  # needs_review: skipped
        ("holdout", 0.9, True, False),
        ("tune", 0.9, True, False),
    ]  # must never be judged
    for split, conf, judge_pass, human in spec:
        c = conv()
        convs[c.id] = (c, conf, judge_pass)
        labels[c.id] = {"passed": human, "split": split, "quality": 3, "failure_tags": []}

    async def consensus():
        return labels

    async def get_conv(cid):
        return convs[cid][0]

    async def fake_judge(c, *, ensemble_k, scope_id, calibrate_confidence=True):
        seen.append((c.id, calibrate_confidence))
        _, conf, jp = convs[c.id]
        return JudgeVerdict(
            id=uuid.uuid4(),
            conversation_id=c.id,
            judge_config_hash=CFG.hash,
            ensemble_k=ensemble_k,
            created_at=NOW,
            status="ok" if jp is not None else "needs_review",
            passed=jp,
            confidence=conf,
            ensemble_agreement=1.0,
        )

    async def cur(k, *a, **kw):
        return CFG

    from agentbase.arena.data import labels_io

    monkeypatch.setattr(labels_io, "consensus_labels", consensus)
    monkeypatch.setattr(repo, "get_conversation", get_conv)
    monkeypatch.setattr(J, "judge_conversation", fake_judge)
    monkeypatch.setattr(judge_config, "current_judge_config", cur)

    with pytest.raises(IsotonicError, match="sha256:other"):
        run(iso.fit_isotonic("sha256:other"))
    assert not seen  # refused before any judging
    result = run(iso.fit_isotonic(CFG.hash))
    judged = {cid for cid, _ in seen}
    assert judged == {cid for cid, v in labels.items() if v["split"] == "calibrate"}
    assert all(raw is False for _, raw in seen)  # fit sees uncalibrated confidence
    # correct flags: 0.9->(1,0,0)... judge pass vs human: T/T ok, T/F wrong, F/F ok, F/F ok at 0.3
    assert result["n"] == 4 and result["n_skipped_needs_review"] == 1
    assert result["ece_after"] <= result["ece_before"]
    stored = run(iso.load_mapping(CFG.hash))
    assert stored is not None and stored["x"] == result["x"]
    assert json.loads(run(repo.kv_get("isotonic:" + CFG.hash)))["judge_config_hash"] == CFG.hash
    # and a later verdict assembled with it gets the calibrated number, pass/fail untouched
    mk = lambda: J.Vote(findings=[], quality_score=4, confidence=0.9)  # noqa: E731
    v = J.assemble_verdict(conv(), [mk(), mk(), mk()], [], CFG, stored)
    assert v.passed is True and v.confidence == pytest.approx(apply_isotonic(0.9, stored)) and v.confidence < 0.9
