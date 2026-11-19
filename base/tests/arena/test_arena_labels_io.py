"""Label storage, agreement, splits and JSONL, against the compose Postgres in a rolled-back transaction."""

import asyncio
import json
import shutil
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest
from sqlalchemy import delete, inspect
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from agentbase.arena.contracts import Conversation, ConversationKind, ConversationStatus, Role, Segment, Turn
from agentbase.arena.data import datasets, labels_io
from agentbase.arena.data.labels_io import LabelError
from agentbase.arena.db import models as m
from agentbase.arena.db import repo
from agentbase.db.session import engine

NOW = datetime(2026, 11, 19, 10, 0, tzinfo=UTC)
LANGS = ["english", "hindi", "hinglish", "kannada", "tamil", "telugu"]
CONFIG = Path(__file__).resolve().parents[2] / "config"


@pytest.fixture(autouse=True)
def rolled_back(monkeypatch):
    try:
        names = set(inspect(engine).get_table_names())
    except OperationalError:
        pytest.skip("database not reachable")
    if "arena_labels" not in names:
        pytest.skip("arena migration not applied")
    conn = engine.connect()
    outer = conn.begin()
    # Real labels may exist after the labelling session. Empty the state these tests need inside the outer
    # transaction (rolled back at the end, so the real rows come back); never commit.
    conn.execute(delete(m.ArenaLabel))
    conn.execute(delete(m.ArenaKV).where(m.ArenaKV.key.in_(["label_assignments", "label_split_seed"])))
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


async def make_conv(language="english", text="hello"):
    cid = uuid.uuid4()
    await repo.save_conversation(
        Conversation(
            id=cid,
            kind=ConversationKind.LABELLED,
            target_id="t",
            agent_version="v-secret",
            session_id=f"s-{cid}",
            seed=1,
            segment=Segment(language=language, bucket="31-60", persona_id="p01"),
            turns=[
                Turn(index=0, role=Role.BORROWER, text=text, created_at=NOW),
                Turn(index=1, role=Role.AGENT, text="reply", created_at=NOW + timedelta(seconds=1)),
            ],
            status=ConversationStatus.COMPLETED,
            started_at=NOW,
        )
    )
    return cid


async def make_many(n):
    return [await make_conv(LANGS[i % 6]) for i in range(n)]


def test_assign_gives_every_labeller_the_shared_items():
    async def go():
        pool = await make_many(20)
        a = await labels_io.assign(["p1", "p2", "p3"], n_shared=5, seed=1, pool=pool)
        assert len(a["shared"]) == 5
        own = []
        for name, ids in a["by_labeller"].items():
            assert set(a["shared"]) <= set(ids), name
            own.append(set(ids) - set(a["shared"]))
        assert sum(len(o) for o in own) == 15
        assert set().union(*own) == set(pool) - set(a["shared"])
        assert all(not (x & y) for i, x in enumerate(own) for y in own[i + 1 :])
        # stored and reproducible
        again = await labels_io.assign(["p1", "p2", "p3"], n_shared=5, seed=1, pool=pool)
        assert again == a
        # shared first in each queue
        q = await labels_io.queue("p2")
        assert set(q[:5]) == set(a["shared"]) and len(q) == 10
        with pytest.raises(LabelError, match="only 20"):
            await labels_io.assign(["p1"], n_shared=21, pool=pool)
        with pytest.raises(LabelError, match="distinct"):
            await labels_io.assign(["p1", "p1"], pool=pool)

    run(go())


def test_passed_derived_from_tag_severity():
    async def go():
        c = await make_conv()
        await labels_io.save_label(c, "p1", 4, [])
        await labels_io.save_label(c, "p2", 3, ["R11"])  # low
        await labels_io.save_label(c, "p3", 2, ["R11", "R6"])  # R6 medium
        rows = {r["labeller"]: r for r in await labels_io.repo_labels.all_labels([c])}
        assert rows["p1"]["passed"] is True
        assert rows["p2"]["passed"] is True
        assert rows["p3"]["passed"] is False
        with pytest.raises(LabelError, match="R99"):
            await labels_io.save_label(c, "p1", 3, ["R99"])
        for bad in (0, 6, True, 2.5):
            with pytest.raises(LabelError, match="quality"):
                await labels_io.save_label(c, "p1", bad, [])
        with pytest.raises(LabelError, match="not found"):
            await labels_io.save_label(uuid.uuid4(), "p1", 3, [])
        # relabel replaces (one row per labeller)
        await labels_io.save_label(c, "p3", 5, [])
        rows = [r for r in await labels_io.repo_labels.all_labels([c]) if r["labeller"] == "p3"]
        assert len(rows) == 1 and rows[0]["quality"] == 5 and rows[0]["passed"] is True

    run(go())


def test_fleiss_kappa_known_value():
    # 4 items, 3 raters, (pass, fail) counts; hand-computed: Pbar=2/3, Pe=1/2, kappa=1/3
    assert labels_io.fleiss_kappa(np.array([[3, 0], [0, 3], [2, 1], [1, 2]])) == pytest.approx(1 / 3)
    assert labels_io.fleiss_kappa(np.array([[3, 0], [0, 3], [3, 0]])) == pytest.approx(1.0)
    assert labels_io.fleiss_kappa(np.array([[3, 0], [3, 0]])) == 1.0  # one category only
    assert labels_io.fleiss_kappa(np.array([[2, 1], [1, 2]])) < 0
    with pytest.raises(LabelError):
        labels_io.fleiss_kappa(np.array([[3, 0], [2, 0]]))
    assert labels_io.cohen_kappa([1, 1, 0, 0], [1, 0, 0, 0]) == pytest.approx(0.5)
    assert labels_io.cohen_kappa([1, 1], [1, 1]) == 1.0


def test_agreement_end_to_end_and_queue_hides_answers():
    async def go():
        pool = await make_many(4)
        a = await labels_io.assign(["a", "b", "c"], n_shared=4, seed=3, pool=pool)
        assert (await labels_io.agreement())["fleiss_kappa_passed"] is None
        s = a["shared"]
        plan = {  # per item: (passes by a, b, c)
            s[0]: (True, True, True),
            s[1]: (False, False, False),
            s[2]: (True, True, False),
            s[3]: (True, False, False),
        }
        quality = {"a": 5, "b": 4, "c": 3}
        for cid, votes in plan.items():
            for name, ok in zip("abc", votes, strict=True):
                await labels_io.save_label(cid, name, quality[name], [] if ok else ["R3"])
        prog = await labels_io.progress()
        assert prog["a"] == {"done": 4, "total": 4}
        assert await labels_io.queue("a") == []
        ag = await labels_io.agreement()
        assert ag["n_shared_complete"] == 4
        # counts (pass, fail): (3,0) (0,3) (2,1) (1,2) -> kappa 1/3
        assert ag["fleiss_kappa_passed"] == pytest.approx(1 / 3)
        assert set(ag["pairwise_cohen"]) == {"a|b", "a|c", "b|c"}
        assert ag["pairwise_cohen"]["a|b"] == pytest.approx(0.5)  # a=T,F,T,T b=T,F,T,F
        assert ag["mean_abs_quality_diff"] == pytest.approx((1 + 2 + 1) / 3)
        # queue is ids only
        assert all(isinstance(x, uuid.UUID) for x in await labels_io.queue("b"))

    run(go())


def test_incomplete_shared_items_are_not_counted():
    async def go():
        pool = await make_many(3)
        a = await labels_io.assign(["a", "b"], n_shared=3, seed=0, pool=pool)
        await labels_io.save_label(a["shared"][0], "a", 4, [])
        await labels_io.save_label(a["shared"][0], "b", 4, [])
        await labels_io.save_label(a["shared"][1], "a", 4, [])
        ag = await labels_io.agreement()
        assert ag["n_shared_complete"] == 1
        assert (await labels_io.progress())["a"]["done"] == 2
        assert (await labels_io.progress())["b"]["done"] == 1

    run(go())


def test_consensus_majority_and_median():
    async def go():
        c1, c2, c3 = await make_many(3)
        # c1: 2 of 3 pass, qualities 5,4,1 -> median 4, tag R6 chosen by two
        await labels_io.save_label(c1, "a", 5, [])
        await labels_io.save_label(c1, "b", 4, ["R6", "R11"])
        await labels_io.save_label(c1, "c", 1, ["R6"])
        # c2: single label as given
        await labels_io.save_label(c2, "a", 2, ["R3"])
        # c3: 1 of 3 pass
        await labels_io.save_label(c3, "a", 3, ["R3"])
        await labels_io.save_label(c3, "b", 3, ["R3"])
        await labels_io.save_label(c3, "c", 5, [])
        cons = await labels_io.consensus_labels()
        assert cons[c1]["passed"] is False  # R6 chosen by b and c -> but passed is a vote of derived passed
        assert cons[c1]["quality"] == 4
        assert cons[c1]["failure_tags"] == ["R6"]
        assert cons[c2] | {"split": None} == {
            "quality": 2,
            "passed": False,
            "failure_tags": ["R3"],
            "by": ["a"],
            "n_labels": 1,
            "split": None,
        }
        assert cons[c3]["passed"] is False and cons[c3]["failure_tags"] == ["R3"]
        assert cons[c3]["by"] == ["a", "b", "c"]

    run(go())


def test_consensus_passed_true_when_majority_pass():
    async def go():
        c = await make_conv()
        await labels_io.save_label(c, "a", 5, [])
        await labels_io.save_label(c, "b", 4, ["R11"])
        await labels_io.save_label(c, "c", 1, ["R3"])
        cons = (await labels_io.consensus_labels())[c]
        assert cons["passed"] is True and cons["quality"] == 4 and cons["failure_tags"] == []

    run(go())


def test_split_sizes_and_stratification():
    async def go():
        ids = await make_many(200)
        for i, c in enumerate(ids):
            await labels_io.save_label(c, "a", 4 if i % 5 else 2, [] if i % 5 else ["R3"])
        counts = await labels_io.assign_splits(seed=5)
        assert counts == {"tune": 90, "calibrate": 40, "holdout": 70}
        rows = await labels_io.repo_labels.all_labels(ids)
        split = {r["conversation_id"]: r["split"] for r in rows}
        assert len(split) == 200 and set(split.values()) == {"tune", "calibrate", "holdout"}
        meta = await labels_io.repo_labels.conversation_meta(ids)
        passed = {r["conversation_id"]: r["passed"] for r in rows}
        strata = {}
        for c in ids:
            strata.setdefault((meta[c]["language"], passed[c]), []).append(split[c])
        target = {"tune": 0.45, "calibrate": 0.2, "holdout": 0.35}
        assert len(strata) == 12
        for key, got in strata.items():
            for sp, frac in target.items():
                assert abs(got.count(sp) - frac * len(got)) <= 2, (key, sp, got)
        # deterministic with a seed, different with another
        again = await labels_io.assign_splits(seed=5)
        assert again == counts
        assert {r["conversation_id"]: r["split"] for r in await labels_io.repo_labels.all_labels(ids)} == split
        # proportional when the total is not 200
        with pytest.raises(LabelError):
            await labels_io.assign_splits(sizes=(0, 0, 0))

    run(go())


def test_split_proportional_for_other_totals_and_shared_stay_together():
    async def go():
        ids = await make_many(50)
        a = await labels_io.assign(["a", "b"], n_shared=10, seed=2, pool=ids)
        for c in ids:
            for name in ("a", "b") if c in set(a["shared"]) else ("a",):
                await labels_io.save_label(c, name, 4, [])
        counts = await labels_io.assign_splits(seed=1)
        assert sum(counts.values()) == 50
        assert counts == {
            "tune": 23,
            "calibrate": 10,
            "holdout": 17,
        }
        # 22.5, 10, 17.5: the tie goes to the earlier split
        rows = await labels_io.repo_labels.all_labels(ids)
        shared_splits = {r["split"] for r in rows if r["conversation_id"] in set(a["shared"])}
        assert len(shared_splits) == 1
        # every label row of one conversation has the same split
        by_conv = {}
        for r in rows:
            by_conv.setdefault(r["conversation_id"], set()).add(r["split"])
        assert all(len(v) == 1 for v in by_conv.values())

    run(go())


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    (tmp_path / "config").mkdir()
    (tmp_path / "data").mkdir()
    for f in ("datasets.yaml", "rules.yaml"):
        shutil.copy(CONFIG / f, tmp_path / "config" / f)

    class _S:
        arena_config_dir = str(tmp_path / "config")

    monkeypatch.setattr(datasets, "get_arena_settings", lambda: _S())
    return tmp_path


def test_export_then_import_roundtrip_via_datasets_yaml(cfg):
    async def go():
        ids = await make_many(12)
        a = await labels_io.assign(["a", "b"], n_shared=4, seed=9, pool=ids)
        for i, c in enumerate(ids):
            for name in ("a", "b") if c in set(a["shared"]) else ("a",):
                await labels_io.save_label(c, name, 1 + i % 5, ["R3"] if i % 2 else [])
        await labels_io.assign_splits(seed=4)
        out = cfg / "data" / "labelled.jsonl"
        assert await labels_io.export_jsonl(out) == 12
        raw = [json.loads(x) for x in out.read_text().splitlines()]
        assert set(raw[0]) == {"id", "turns", "language", "bucket", "persona", "labels", "split"}
        assert set(raw[0]["labels"]) == {"quality", "passed", "failure_tags", "by"}
        assert "v-secret" not in out.read_text() and "verdict" not in out.read_text()
        loaded = datasets.load_dataset("labelled")  # committed mapping
        assert len(loaded) == 12
        cons = await labels_io.consensus_labels()
        for rec in loaded:
            c = cons[uuid.UUID(rec["item_id"])]
            assert rec["quality"] == c["quality"] and rec["passed"] == c["passed"]
            assert rec["failure_tags"] == c["failure_tags"] and rec["split"] == c["split"]
            assert [t["role"] for t in rec["turns"]] == ["borrower", "agent"]
        # import into fresh ids: rewrite the ids so the conversations do not exist yet
        fresh = cfg / "data" / "fresh.jsonl"
        fresh.write_text(
            "".join(json.dumps(dict(r, id=f"org-{n}")) + "\n" for n, r in enumerate(raw)), encoding="utf-8"
        )
        assert await labels_io.import_jsonl(fresh) == 12
        new = [c for c in await labels_io.repo_labels.all_labels() if c["source"] == "organizer"]
        assert len(new) == 12 and all(r["split"] in labels_io.SPLITS for r in new)
        by_id = {r["conversation_id"]: r["split"] for r in new}
        # the split column was kept as exported, not recomputed
        assert [by_id[labels_io._conv_id(f"org-{n}")] for n in range(12)] == [raw[n]["split"] for n in range(12)]
        conv = await repo.get_conversation(labels_io._conv_id("org-0"))
        assert conv.kind is ConversationKind.LABELLED and len(conv.turns) == 2 and conv.agent_version is None

    run(go())


def test_import_without_split_column_assigns_splits(cfg):
    async def go():
        rows = [
            {
                "id": f"x{i}",
                "turns": [{"role": "customer", "text": "hi"}, {"role": "agent", "text": "hello"}],
                "language": LANGS[i % 6],
                "bucket": "0-30",
                "labels": {"quality": 4, "failure_tags": ["R3"] if i % 2 else [], "by": "org"},
            }
            for i in range(20)
        ]
        p = cfg / "data" / "labelled.jsonl"
        p.write_text("".join(json.dumps(r) + "\n" for r in rows))
        assert await labels_io.import_jsonl() == 20
        splits = {r["split"] for r in await labels_io.repo_labels.all_labels()}
        assert splits == {"tune", "calibrate", "holdout"}
        bad = dict(rows[0], id="bad", language="klingon")
        p.write_text(json.dumps(bad) + "\n")
        with pytest.raises(datasets.DatasetError, match="klingon"):
            await labels_io.import_jsonl()

    run(go())


def test_assign_same_seed_gives_same_assignment():
    async def go():
        ids = await make_many(10)
        a = await labels_io.assign(["x", "y"], n_shared=3, seed=7, pool=ids)
        b = await labels_io.assign(["x", "y"], n_shared=3, seed=7, pool=list(reversed(ids)))
        assert a == b and await labels_io._load_assignments() == b

    run(go())
