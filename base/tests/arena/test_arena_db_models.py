"""Arena tables: the metadata lists every arena table, and (when the DB is reachable and migrated) they work."""

import uuid

import pytest
from sqlalchemy import inspect
from sqlalchemy.exc import OperationalError

import agentbase.arena.db.models as m
from agentbase.db.models import Base
from agentbase.db.session import SessionLocal, engine

EXPECTED_TABLES = {
    "arena_targets", "arena_agent_versions", "arena_campaigns", "arena_tactics", "arena_attack_plans",
    "arena_conversations", "arena_turns", "arena_judge_configs", "arena_verdicts", "arena_test_cases",
    "arena_replays", "arena_clusters", "arena_cluster_members", "arena_eval_runs", "arena_eval_items",
    "arena_segment_results", "arena_gate_results", "arena_labels", "arena_calibration_runs",
    "arena_llm_calls", "arena_kv", "arena_round_scripts", "arena_round_regressions",
    "arena_runs", "arena_run_events", "arena_run_decisions",
}  # fmt: skip


def test_metadata_contains_exactly_the_planned_arena_tables():
    arena = {name for name in Base.metadata.tables if name.startswith("arena_")}
    assert arena == EXPECTED_TABLES


@pytest.fixture(scope="module")
def migrated_db():
    try:
        names = set(inspect(engine).get_table_names())
    except OperationalError:
        pytest.skip("database not reachable")
    if not EXPECTED_TABLES <= names:
        pytest.skip("arena migration not applied (run: alembic upgrade head)")
    return names


def test_migration_created_every_table_and_left_checkpointer_alone(migrated_db):
    assert EXPECTED_TABLES <= migrated_db
    if "checkpoints" in migrated_db:  # created outside Alembic; the arena migration must never drop it
        assert {"checkpoint_blobs", "checkpoint_writes", "checkpoint_migrations"} <= migrated_db


def test_rows_round_trip_and_constraints_hold(migrated_db):
    with SessionLocal() as session:
        try:
            session.add(
                m.ArenaTarget(id="t-test", name="T", owner="us", base_url="http://x", adapter="http_chat")
            )
            session.flush()
            session.add(
                m.ArenaAgentVersion(
                    id="v-test", target_id="t-test", endpoint_url="http://x/v", origin="baseline", status="candidate"
                )
            )
            session.add(m.ArenaKV(key="zz-test-roundtrip", value="0"))
            session.flush()
            target = session.get(m.ArenaTarget, "t-test")
            assert target.adapter_config == {} and target.enabled is True
            assert session.get(m.ArenaKV, "zz-test-roundtrip").updated_at is not None
        finally:
            session.rollback()


def test_session_id_is_unique_per_conversation(migrated_db):
    from datetime import UTC, datetime

    from sqlalchemy.exc import IntegrityError

    def conv(session_id):
        return m.ArenaConversation(
            id=uuid.uuid4(), kind="attack", target_id="own", session_id=session_id, seed=1, language="hindi",
            bucket="0-30", persona_id="P01", status="running", started_at=datetime.now(UTC),
        )  # fmt: skip

    with SessionLocal() as session:
        try:
            session.add(conv("dup"))
            session.flush()
            session.add(conv("dup"))
            with pytest.raises(IntegrityError):
                session.flush()
        finally:
            session.rollback()
