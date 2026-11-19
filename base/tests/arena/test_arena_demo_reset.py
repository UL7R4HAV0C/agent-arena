"""demo-reset against the compose Postgres inside a rolled-back transaction (nothing is ever committed)."""

import json
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import delete, func, inspect, select
from sqlalchemy.exc import OperationalError

from agentbase.arena.cli import build_parser, main
from agentbase.arena.commands import demo_reset
from agentbase.arena.db import models as m
from agentbase.db.session import engine

NOW = datetime(2026, 11, 19, 10, 0, tzinfo=UTC)
TAG = uuid.uuid4().hex[:8]


@pytest.fixture
def conn():
    try:
        names = set(inspect(engine).get_table_names())
    except OperationalError:
        pytest.skip("database not reachable")
    if "arena_labels" not in names:
        pytest.skip("arena migration not applied")
    c = engine.connect()
    outer = c.begin()
    yield c
    outer.rollback()
    c.close()


def _id_in(conn, model, col, value) -> bool:
    return conn.execute(select(func.count()).select_from(model).where(col == value)).scalar_one() == 1


def _seed(conn):
    """One labelled conversation (turn, verdict, label, case, replay) plus a full unlabelled campaign tree."""
    ids = {k: uuid.uuid4() for k in "camp plan labelled other eval case cluster replay".split()}
    jh = f"jc-{TAG}"
    conn.execute(
        m.ArenaJudgeConfig.__table__.insert().values(
            hash=jh, provider="p", model="m", prompt_hash="a", rules_hash="b", ensemble_k=1, frozen=False, config={}
        )
    )

    def conv(cid, kind):
        conn.execute(
            m.ArenaConversation.__table__.insert().values(
                id=cid,
                kind=kind,
                target_id="own",
                session_id=f"s-{cid}",
                seed=1,
                language="english",
                bucket="31-60",
                persona_id="p01",
                status="completed",
                started_at=NOW,
                campaign_id=ids["camp"],
            )
        )
        conn.execute(m.ArenaTurn.__table__.insert().values(conversation_id=cid, idx=0, role="borrower", text="hi"))
        conn.execute(
            m.ArenaVerdict.__table__.insert().values(
                id=uuid.uuid4(),
                conversation_id=cid,
                judge_config_hash=jh,
                status="ok",
                severity="none",
                confidence=0.9,
                ensemble_k=1,
                ensemble_agreement=1.0,
            )
        )

    conv(ids["labelled"], "labelled")
    conv(ids["other"], "attack")
    conn.execute(
        m.ArenaLabel.__table__.insert().values(
            conversation_id=ids["labelled"],
            labeller=f"l-{TAG}",
            quality=4,
            passed=True,
            failure_tags=[],
            split="tune",
            source="team",
        )
    )
    conn.execute(
        m.ArenaCampaign.__table__.insert().values(id=ids["camp"], status="completed", seed=1, spec={}, budget={})
    )
    conn.execute(
        m.ArenaAttackPlan.__table__.insert().values(
            id=ids["plan"],
            campaign_id=ids["camp"],
            target_id="own",
            persona_id="p01",
            account_id="A-1",
            language="english",
            max_turns=4,
            seed=1,
        )
    )
    conn.execute(
        m.ArenaEvalRun.__table__.insert().values(
            id=ids["eval"],
            candidate_version="a",
            baseline_version="b",
            suite_id="s",
            seed=1,
            judge_config_hash=jh,
            status="done",
            n_items_planned=1,
            budget={},
        )
    )
    conn.execute(
        m.ArenaGateResult.__table__.insert().values(
            id=uuid.uuid4(), version="a", baseline_version="b", eval_run_id=ids["eval"], passed=True, result={}
        )
    )
    conn.execute(
        m.ArenaCluster.__table__.insert().values(
            id=ids["cluster"],
            scope="campaign",
            target_id="own",
            primary_rule_id="R1",
            severity="high",
            size=1,
            representative_conversation_id=ids["other"],
            label="l",
            triage_note="n",
            method="rule",
        )
    )
    conn.execute(
        m.ArenaClusterMember.__table__.insert().values(cluster_id=ids["cluster"], conversation_id=ids["other"])
    )
    conn.execute(
        m.ArenaTestCase.__table__.insert().values(
            id=ids["case"],
            source_conversation_id=ids["other"],
            target_id="own",
            persona_id="p01",
            script={},
            script_hash=f"h-{TAG}",
            seed=1,
            expected_severity="high",
            status="verified",
            cluster_id=ids["cluster"],
        )
    )
    conn.execute(
        m.ArenaReplay.__table__.insert().values(
            id=ids["replay"],
            test_case_id=ids["case"],
            conversation_id=ids["other"],
            purpose="verify",
            reproduced=True,
            eval_run_id=ids["eval"],
        )
    )
    conn.execute(
        m.ArenaTactic.__table__.insert().values(
            id=f"coach-{TAG}", name="n", family="f", description="d", origin="coach"
        )
    )
    conn.execute(
        m.ArenaTactic.__table__.insert().values(
            id=f"lib-{TAG}", name="n", family="f", description="d", origin="library"
        )
    )
    conn.execute(
        m.ArenaLlmCall.__table__.insert().values(
            scope_id=f"sc-{TAG}",
            role="judge",
            provider="p",
            model="m",
            input_tokens=1,
            output_tokens=1,
            latency_ms=1,
            status="ok",
        )
    )
    for k in (
        "kill",
        "armsrace",
        "demo:last",
        "aa:x",
        "loadtest:r",
        "timedeval:t",
        "unseal:s",
        "isotonic:i",
        "label_assignments",
        "other:key",
    ):
        conn.execute(delete(m.ArenaKV).where(m.ArenaKV.key == k))
        conn.execute(m.ArenaKV.__table__.insert().values(key=k, value="v"))
    return ids, jh


def _kv(conn):
    return set(conn.execute(select(m.ArenaKV.key)).scalars())


def test_labels_calibration_and_versions_survive(conn, tmp_path):
    ids, jh = _seed(conn)
    conn.execute(
        m.ArenaCalibrationRun.__table__.insert().values(
            id=uuid.uuid4(),
            judge_config_hash=jh,
            n_tune=1,
            n_calibrate=1,
            n_holdout=1,
            kappa_binary=0.5,
            kappa_weighted=0.5,
            kappa_ci_low=0.1,
            kappa_ci_high=0.9,
        )
    )
    before = {
        t.name: conn.execute(select(func.count()).select_from(t)).scalar_one()
        for t in (
            m.ArenaTarget.__table__,
            m.ArenaAgentVersion.__table__,
            m.ArenaJudgeConfig.__table__,
            m.ArenaCalibrationRun.__table__,
            m.ArenaLabel.__table__,
        )
    }
    demo_reset.reset_database(conn, keep_testcases=False, backup_dir=tmp_path / "b")
    after = {
        t.name: conn.execute(select(func.count()).select_from(t)).scalar_one()
        for t in (
            m.ArenaTarget.__table__,
            m.ArenaAgentVersion.__table__,
            m.ArenaJudgeConfig.__table__,
            m.ArenaCalibrationRun.__table__,
            m.ArenaLabel.__table__,
        )
    }
    assert after == before
    assert _id_in(conn, m.ArenaConversation, m.ArenaConversation.id, ids["labelled"])
    assert _id_in(conn, m.ArenaTurn, m.ArenaTurn.conversation_id, ids["labelled"])
    assert _id_in(conn, m.ArenaVerdict, m.ArenaVerdict.conversation_id, ids["labelled"])
    kv = _kv(conn)
    for k in ("aa:x", "loadtest:r", "timedeval:t", "unseal:s", "isotonic:i", "label_assignments", "other:key"):
        assert k in kv, k


def test_campaign_data_cleared(conn, tmp_path):
    ids, _ = _seed(conn)
    demo_reset.reset_database(conn, keep_testcases=False, backup_dir=tmp_path / "b")
    gone = [
        (m.ArenaConversation, m.ArenaConversation.id, "other"),
        (m.ArenaTurn, m.ArenaTurn.conversation_id, "other"),
        (m.ArenaVerdict, m.ArenaVerdict.conversation_id, "other"),
        (m.ArenaCampaign, m.ArenaCampaign.id, "camp"),
        (m.ArenaAttackPlan, m.ArenaAttackPlan.id, "plan"),
        (m.ArenaEvalRun, m.ArenaEvalRun.id, "eval"),
        (m.ArenaGateResult, m.ArenaGateResult.eval_run_id, "eval"),
        (m.ArenaCluster, m.ArenaCluster.id, "cluster"),
        (m.ArenaTestCase, m.ArenaTestCase.id, "case"),
        (m.ArenaReplay, m.ArenaReplay.id, "replay"),
    ]
    for model, col, key in gone:
        assert not _id_in(conn, model, col, ids[key]), model.__tablename__
    for model in (m.ArenaEvalItem, m.ArenaSegmentResult, m.ArenaClusterMember, m.ArenaEvalRun):
        assert conn.execute(select(func.count()).select_from(model)).scalar_one() == 0, model.__tablename__
    assert not _id_in(conn, m.ArenaTactic, m.ArenaTactic.id, f"coach-{TAG}")
    assert _id_in(conn, m.ArenaTactic, m.ArenaTactic.id, f"lib-{TAG}")  # only coach tactics go
    kv = _kv(conn)
    assert not kv & {"kill", "armsrace", "demo:last"}
    assert "aa:x" in kv


def test_keep_testcases_flag(conn, tmp_path):
    ids, _ = _seed(conn)
    demo_reset.reset_database(conn, keep_testcases=True, backup_dir=tmp_path / "b")
    case = conn.execute(select(m.ArenaTestCase).where(m.ArenaTestCase.id == ids["case"])).mappings().one()
    assert case["cluster_id"] is None  # clusters are gone, so the pointer is cleared
    replay = conn.execute(select(m.ArenaReplay).where(m.ArenaReplay.id == ids["replay"])).mappings().one()
    assert replay["eval_run_id"] is None
    # the conversation the kept case and replay point at must survive (foreign keys)
    assert _id_in(conn, m.ArenaConversation, m.ArenaConversation.id, ids["other"])
    assert not _id_in(conn, m.ArenaCluster, m.ArenaCluster.id, ids["cluster"])
    assert not _id_in(conn, m.ArenaCampaign, m.ArenaCampaign.id, ids["camp"])


def test_backup_written_before_delete(conn, tmp_path, monkeypatch):
    ids, _ = _seed(conn)
    seen = {}
    real = demo_reset.delete_campaign_data

    def spy(c, keep):
        # at the moment of the first delete the backup must already be complete on disk
        f = tmp_path / "b" / "arena_conversations.jsonl"
        seen["rows"] = [json.loads(line)["id"] for line in f.read_text().splitlines()]
        real(c, keep)

    monkeypatch.setattr(demo_reset, "delete_campaign_data", spy)
    demo_reset.reset_database(conn, keep_testcases=False, backup_dir=tmp_path / "b")
    assert str(ids["other"]) in seen["rows"] and str(ids["labelled"]) in seen["rows"]
    assert len(list((tmp_path / "b").glob("arena_*.jsonl"))) == len(demo_reset._arena_tables())


def test_failed_backup_deletes_nothing(conn, tmp_path):
    ids, _ = _seed(conn)
    blocker = tmp_path / "file"
    blocker.write_text("x")
    with pytest.raises(demo_reset.BackupError, match="could not write the backup"):
        demo_reset.reset_database(conn, keep_testcases=False, backup_dir=blocker / "sub")
    assert _id_in(conn, m.ArenaConversation, m.ArenaConversation.id, ids["other"])


def test_refuses_without_yes(monkeypatch, capsys):
    monkeypatch.setattr(demo_reset, "reset_database", lambda *a, **k: pytest.fail("must not touch the database"))
    assert main(["demo-reset"]) == 2
    assert "--yes" in capsys.readouterr().err


def test_help_warns_about_make_reset(capsys):
    parser = build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["demo-reset", "--help"])
    out = capsys.readouterr().out
    assert "make reset" in out and "hour 12" in out and "--keep-testcases" in out


def test_mocklender_and_reload_failures_are_warnings_not_crashes(monkeypatch):
    import asyncio

    import httpx

    import agentbase.arena.api.deps as deps
    import agentbase.arena.sandbox as sandbox

    def client(*a, **k):
        return httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(500)))

    async def boom():
        raise RuntimeError("agents down")

    monkeypatch.setattr(sandbox, "get_sandboxed_client", client)
    monkeypatch.setattr(deps, "startup_bootstrap", boom)
    warnings = asyncio.run(demo_reset._reset_mocklender_and_reload())
    assert any("HTTP 500" in w for w in warnings) and any("agent reload failed" in w for w in warnings)
    assert any("/agents/reload returned HTTP 500" in w for w in warnings)  # agents service reload is attempted too


def test_unlabelled_labelled_conversation_and_llm_calls_survive(conn, tmp_path):
    ids, _ = _seed(conn)
    conn.execute(delete(m.ArenaLabel))  # no label rows at all: kind='labelled' alone must keep the conversation
    calls_before = conn.execute(select(func.count()).select_from(m.ArenaLlmCall)).scalar_one()
    assert calls_before >= 1
    demo_reset.reset_database(conn, keep_testcases=False, backup_dir=tmp_path / "b")
    assert _id_in(conn, m.ArenaConversation, m.ArenaConversation.id, ids["labelled"])
    assert _id_in(conn, m.ArenaTurn, m.ArenaTurn.conversation_id, ids["labelled"])
    assert not _id_in(conn, m.ArenaConversation, m.ArenaConversation.id, ids["other"])
    assert conn.execute(select(func.count()).select_from(m.ArenaLlmCall)).scalar_one() == calls_before
