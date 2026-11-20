"""Kappa maths, the needs_review rule and the holdout lock (DB work runs in a rolled-back transaction)."""

import asyncio
import random
import uuid
from datetime import UTC, datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from agentbase.arena.api import routes_calibration
from agentbase.arena.commands import calibrate as calibrate_cmd
from agentbase.arena.contracts import Conversation, ConversationKind, ConversationStatus, JudgeVerdict, Segment
from agentbase.arena.db import models as m
from agentbase.arena.db import repo
from agentbase.arena.judge import calibration as cal
from agentbase.arena.judge.calibration import CalibrationError, HoldoutAlreadyUsed
from agentbase.db.session import engine

NOW = datetime(2026, 11, 19, 10, 0, tzinfo=UTC)


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def rolled_back(monkeypatch):
    cal.reset_state()
    try:
        names = set(inspect(engine).get_table_names())
    except OperationalError:
        pytest.skip("database not reachable")
    if "arena_calibration_runs" not in names:
        pytest.skip("arena migration not applied")
    conn = engine.connect()
    outer = conn.begin()
    monkeypatch.setattr(
        repo,
        "_new_session",
        lambda: Session(bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False),
    )
    # an empty calibration table inside this transaction: real runs may exist outside it
    conn.execute(m.ArenaCalibrationRun.__table__.delete())
    yield conn
    outer.rollback()
    conn.close()
    cal.reset_state()


# ---------------------------------------------------------------- maths


def test_cohen_kappa_known_values():
    # hand-computed: po=0.7, pe=0.7*0.6+0.3*0.4=0.54 -> 0.16/0.46
    a = [1] * 5 + [1] * 2 + [0] * 1 + [0] * 2
    b = [1] * 5 + [0] * 2 + [1] * 1 + [0] * 2
    assert cal.cohen_kappa(a, b) == pytest.approx(0.16 / 0.46)
    assert cal.cohen_kappa([1, 0, 1, 0], [1, 0, 1, 0]) == 1.0
    assert cal.cohen_kappa([1, 1, 1], [1, 1, 1]) == 1.0  # both constant and equal
    assert cal.cohen_kappa([1, 1, 1], [0, 0, 0]) == 0.0  # p_e == 0 here, but total disagreement
    assert cal.cohen_kappa([1, 0], [0, 1]) == pytest.approx(-1.0)
    with pytest.raises(CalibrationError, match="equal length"):
        cal.cohen_kappa([1], [1, 0])
    with pytest.raises(CalibrationError, match="at least one"):
        cal.cohen_kappa([], [])
    # quadratic weights: off by one on 1..5 with spread-out ratings
    assert cal.weighted_kappa([1, 2, 3, 4, 5], [1, 2, 3, 4, 5]) == 1.0
    assert cal.weighted_kappa([3, 3, 3], [3, 3, 3]) == 1.0
    assert cal.weighted_kappa([1, 5], [5, 1]) == pytest.approx(-1.0)
    near = cal.weighted_kappa([1, 2, 3, 4, 5], [2, 2, 3, 4, 4])
    far = cal.weighted_kappa([1, 2, 3, 4, 5], [5, 2, 3, 4, 1])
    assert near > 0.8 > far
    with pytest.raises(CalibrationError, match="1..5"):
        cal.weighted_kappa([0, 1], [1, 1])


def test_kappa_matches_sklearn_on_random_labels():
    sk = pytest.importorskip("sklearn.metrics")
    rng = random.Random(7)
    for _ in range(25):
        n = rng.randint(5, 60)
        a = [rng.randint(0, 1) for _ in range(n)]
        b = [x if rng.random() < 0.7 else rng.randint(0, 1) for x in a]
        assert cal.cohen_kappa(a, b) == pytest.approx(sk.cohen_kappa_score(a, b))
        qa = [rng.randint(1, 5) for _ in range(n)]
        qb = [min(5, max(1, x + rng.randint(-1, 1))) for x in qa]
        assert cal.weighted_kappa(qa, qb) == pytest.approx(
            sk.cohen_kappa_score(qa, qb, weights="quadratic", labels=[1, 2, 3, 4, 5])
        )


def test_bootstrap_ci_contains_point_and_is_seeded():
    rng = random.Random(3)
    a = [rng.randint(0, 1) for _ in range(80)]
    b = [x if rng.random() < 0.8 else 1 - x for x in a]
    kw = dict(b_resamples=300, level=0.95, seed=11)
    lo, hi = cal.bootstrap_kappa_ci(a, b, **kw)
    assert lo <= cal.cohen_kappa(a, b) <= hi
    assert lo < hi
    assert cal.bootstrap_kappa_ci(a, b, **kw) == (lo, hi)
    assert cal.bootstrap_kappa_ci(a, b, **{**kw, "seed": 12}) != (lo, hi)
    wide = cal.bootstrap_kappa_ci(a, b, b_resamples=300, level=0.99, seed=11)
    narrow = cal.bootstrap_kappa_ci(a, b, b_resamples=300, level=0.5, seed=11)
    assert wide[1] - wide[0] > narrow[1] - narrow[0]
    with pytest.raises(CalibrationError, match="level"):
        cal.bootstrap_kappa_ci(a, b, b_resamples=10, level=1.5, seed=1)


# ---------------------------------------------------------------- report


def verdict(cid, *, passed=True, status="ok", quality=4, hash="h"):
    return JudgeVerdict(
        id=uuid.uuid4(),
        conversation_id=cid,
        judge_config_hash=hash,
        status=status,
        quality_score=quality if status == "ok" else None,
        passed=passed if status == "ok" else None,
        confidence=0.9,
        created_at=NOW,
    )


def rows_for(spec):
    """spec: list of (human_passed, judge: 'pass'|'fail'|'needs_review', language)."""
    out = []
    for hp, j, lang in spec:
        cid = uuid.uuid4()
        v = verdict(cid, passed=(j == "pass"), status="needs_review" if j == "needs_review" else "ok")
        out.append({"human_passed": hp, "human_quality": 4, "verdict": v, "language": lang})
    return out


def test_needs_review_counts_as_disagreement():
    spec = [(True, "pass", "english"), (False, "fail", "hindi"), (True, "pass", "hindi"), (False, "fail", "english")]
    clean = cal.build_report(hash="h", split="tune", rows=rows_for(spec), b_resamples=50, seed=1)
    assert clean.kappa_binary == 1.0 and clean.n_needs_review == 0
    # the same judge answers, but one verdict is needs_review: that is a disagreement even though it was "right"
    spec2 = [(True, "needs_review", "english"), *spec[1:]]
    rep = cal.build_report(hash="h", split="tune", rows=rows_for(spec2), b_resamples=50, seed=1)
    assert rep.n_needs_review == 1
    assert rep.kappa_binary == pytest.approx(cal.cohen_kappa([1, 0, 1, 0], [0, 0, 1, 0]))
    assert rep.kappa_binary < 1.0
    assert rep.confusion["human_pass__judge_needs_review"] == 1
    assert rep.per_language["english"]["n_needs_review"] == 1
    assert rep.per_language["hindi"]["agreement"] == 1.0
    # human fail + needs_review is also a disagreement
    rep2 = cal.build_report(
        hash="h", split="tune", rows=rows_for([(False, "needs_review", "tamil")] * 2 + spec), b_resamples=20, seed=1
    )
    assert rep2.confusion["human_fail__judge_needs_review"] == 2
    # weighted kappa is None when no pair has a judge quality
    only_review = cal.build_report(
        hash="h", split="tune", rows=rows_for([(True, "needs_review", "tamil")]), b_resamples=5, seed=1
    )
    assert only_review.kappa_weighted is None
    with pytest.raises(CalibrationError, match="no labelled"):
        cal.build_report(hash="h", split="tune", rows=[], b_resamples=5, seed=1)


# ---------------------------------------------------------------- holdout lock


def conv(language="english"):
    return Conversation(
        id=uuid.uuid4(),
        kind=ConversationKind.LABELLED,
        target_id="t",
        agent_version="v0",
        session_id="s",
        seed=1,
        segment=Segment(language=language, bucket="31-60", persona_id="p01"),
        turns=[],
        status=ConversationStatus.COMPLETED,
        started_at=NOW,
    )


@pytest.fixture
def fake_world(monkeypatch):
    """Three labelled conversations in each split; the judge agrees with humans unless told otherwise."""
    convs, labels, calls = {}, {}, []
    for split in cal.SPLITS:
        for i in range(6):
            c = conv("hindi" if i % 2 else "english")
            convs[c.id] = c
            labels[c.id] = {"passed": i % 3 != 0, "quality": 3 + i % 3, "split": split, "failure_tags": []}

    async def consensus():
        return labels

    async def get_conv(cid):
        return convs.get(cid)

    state = {"agree": True}

    async def fake_judge(c, *, ensemble_k, scope_id):
        calls.append(scope_id)
        hp = labels[c.id]["passed"]
        return verdict(c.id, passed=hp if state["agree"] else not hp, quality=labels[c.id]["quality"])

    monkeypatch.setattr(cal.labels_io, "consensus_labels", consensus)
    monkeypatch.setattr(repo, "get_conversation", get_conv)
    monkeypatch.setattr(cal, "judge_conversation", fake_judge)
    return state, calls


def test_holdout_second_run_blocked_without_force(fake_world, rolled_back):
    state, calls = fake_world

    async def go():
        first = await cal.evaluate_split("holdout")
        assert first.split == "holdout" and first.n == 6 and first.kappa_binary == 1.0 and not first.forced
        n_calls = len(calls)
        with pytest.raises(HoldoutAlreadyUsed, match=first.judge_config_hash):
            await cal.evaluate_split("holdout")
        assert len(calls) == n_calls  # blocked before any judging
        assert await cal.is_calibrated(first.judge_config_hash)
        # frozen after the holdout run
        row = rolled_back.execute(
            select(m.ArenaJudgeConfig.frozen).where(m.ArenaJudgeConfig.hash == first.judge_config_hash)
        ).scalar()
        assert row is True
        # force runs again and is stored as forced; the worse run is now the latest
        state["agree"] = False
        forced = await cal.evaluate_split("holdout", force=True)
        assert forced.forced and forced.kappa_binary < 0
        latest = await cal.latest_holdout_report()
        assert latest.forced and latest.kappa_binary == pytest.approx(forced.kappa_binary)
        assert latest.per_language.keys() == forced.per_language.keys() and "_meta" not in latest.per_language
        assert latest.kappa_weighted == pytest.approx(forced.kappa_weighted)
        # tune and calibrate are never stored
        before = rolled_back.execute(select(m.ArenaCalibrationRun.id)).all()
        state["agree"] = True
        for split in ("tune", "calibrate"):
            r = await cal.evaluate_split(split)
            assert r.split == split and r.n == 6
        assert len(rolled_back.execute(select(m.ArenaCalibrationRun.id)).all()) == len(before)

    run(go())


def test_concurrent_holdout_runs_only_one_wins(fake_world, monkeypatch):
    # the test's single shared connection cannot take parallel threads: serialise the DB calls, not the runs
    lock = asyncio.Lock
    original = repo._run
    guard = {}

    async def serial_run(fn):
        g = guard.setdefault("lock", lock())
        async with g:
            return await original(fn)

    monkeypatch.setattr(repo, "_run", serial_run)

    async def go():
        results = await asyncio.gather(*(cal.evaluate_split("holdout") for _ in range(8)), return_exceptions=True)
        ok = [r for r in results if isinstance(r, cal.CalibrationReport)]
        blocked = [r for r in results if isinstance(r, HoldoutAlreadyUsed)]
        assert len(ok) == 1 and len(blocked) == 7, results
        assert not cal._inflight_holdouts

    run(go())


def test_is_calibrated_false_for_new_hash(fake_world):
    async def go():
        assert await cal.is_calibrated("never-seen-hash") is False
        state, _ = fake_world
        state["agree"] = False
        bad = await cal.evaluate_split("holdout")
        assert bad.kappa_binary < 0.7
        assert await cal.is_calibrated(bad.judge_config_hash) is False  # run exists but kappa too low
        assert await cal.is_calibrated(bad.judge_config_hash, min_kappa=-1.0) is True

    run(go())


def test_bad_split_and_empty_split_name_the_problem(fake_world, monkeypatch):
    async def go():
        with pytest.raises(CalibrationError, match="'dev'"):
            await cal.evaluate_split("dev")  # type: ignore[arg-type]

        async def none():
            return {}

        monkeypatch.setattr(cal.labels_io, "consensus_labels", none)
        with pytest.raises(CalibrationError, match="split 'tune'"):
            await cal.evaluate_split("tune")
        assert not cal._inflight_holdouts
        with pytest.raises(CalibrationError, match="split 'holdout'"):
            await cal.evaluate_split("holdout")
        assert not cal._inflight_holdouts  # reservation released on failure

    run(go())


def test_cli_exit_codes_and_route(fake_world):
    state, _ = fake_world
    import argparse

    assert calibrate_cmd.run(argparse.Namespace(split="tune", force=False)) == 0
    state["agree"] = False
    assert calibrate_cmd.run(argparse.Namespace(split="tune", force=False)) == 1
    state["agree"] = True
    app = FastAPI()
    app.include_router(routes_calibration.router)
    client = TestClient(app)
    none = client.get("/calibration")  # 200 (not 404: the browser logs a failed fetch as a console error)
    assert none.status_code == 200 and none.json()["status"] == "none" and none.json()["reason"]
    r = client.post("/calibration/run", json={"split": "holdout"})
    assert r.status_code == 200 and r.json()["kappa_binary"] == 1.0
    assert client.get("/calibration").json()["split"] == "holdout"
    again = client.post("/calibration/run", json={"split": "holdout"})
    assert again.status_code == 409 and again.json()["error"]["code"] == "HOLDOUT_ALREADY_USED"
    assert client.post("/calibration/run", json={"split": "bogus"}).status_code == 422


def test_forced_rerun_cannot_make_judge_calibrated(rolled_back):
    from agentbase.arena.db import repo_judge

    h = "sha256:forced-rerun-test"
    rolled_back.execute(
        m.ArenaJudgeConfig.__table__.insert().values(
            hash=h, provider="fake", model="f", prompt_hash="p", rules_hash="r", ensemble_k=1, config={}
        )
    )

    async def go():
        assert await repo_judge.insert_calibration_run(_values(h, 0.2), forced=False) is True
        assert await repo_judge.insert_calibration_run(_values(h, 0.3), forced=False) is False  # lock holds
        assert await repo_judge.insert_calibration_run(_values(h, 0.99), forced=True) is True
        return await cal.is_calibrated(h)

    assert run(go()) is False  # the forced 0.99 run is ignored; the first run decides


def _values(h, kappa):
    return {
        "judge_config_hash": h,
        "n_tune": 0,
        "n_calibrate": 0,
        "n_holdout": 1,
        "kappa_binary": kappa,
        "kappa_weighted": 0.0,
        "kappa_ci_low": 0.0,
        "kappa_ci_high": 1.0,
        "confusion": {},
        "per_language": {},
    }
