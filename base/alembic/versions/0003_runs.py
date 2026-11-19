"""orchestrated runs: arena_runs, arena_run_events, arena_run_decisions

Hand-written and additive (never autogenerate: it proposes dropping the LangGraph checkpointer tables). Creates
only the three run tables; the downgrade drops only those three tables and their indexes, so every other table,
including the LangGraph checkpoint tables, is left intact.

Revision ID: 0003_runs
Revises: 0002_round_scripts
Create Date: 2026-11-19

"""
from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0003_runs"
down_revision: Union[str, Sequence[str], None] = "0002_round_scripts"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "arena_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("target_id", sa.Text(), server_default="own", nullable=False),
        sa.Column("config", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("start_version", sa.Text(), nullable=False),
        sa.Column("current_version", sa.Text(), nullable=False),
        sa.Column("promoted_version", sa.Text(), nullable=True),
        sa.Column("current_round", sa.Integer(), server_default="0", nullable=False),
        sa.Column("current_attempt", sa.Integer(), server_default="0", nullable=False),
        sa.Column("stage", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("summary", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("rounds", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("campaign_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("calls_used", sa.Integer(), server_default="0", nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_arena_runs_status", "arena_runs", ["status"])
    op.create_index("ix_arena_runs_started", "arena_runs", ["started_at"])
    op.create_table(
        "arena_run_events",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("ts", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("round", sa.Integer(), nullable=True),
        sa.Column("attempt", sa.Integer(), nullable=True),
        sa.Column("stage", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.ForeignKeyConstraint(["run_id"], ["arena_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_arena_run_events_run_id", "arena_run_events", ["run_id", "id"])
    op.create_table(
        "arena_run_decisions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("round", sa.Integer(), server_default="0", nullable=False),
        sa.Column("attempt", sa.Integer(), server_default="0", nullable=False),
        sa.Column("status", sa.Text(), server_default="pending", nullable=False),
        sa.Column("patch_version", sa.Text(), nullable=True),
        sa.Column("parent_version", sa.Text(), nullable=True),
        sa.Column("recommendation", sa.Text(), server_default="", nullable=False),
        sa.Column("change_log", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("words_before", sa.Integer(), nullable=True),
        sa.Column("words_after", sa.Integer(), nullable=True),
        sa.Column("edited_version", sa.Text(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("decided_by", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["run_id"], ["arena_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_arena_run_decisions_run", "arena_run_decisions", ["run_id"])


def downgrade() -> None:
    op.drop_index("ix_arena_run_decisions_run", table_name="arena_run_decisions")
    op.drop_table("arena_run_decisions")
    op.drop_index("ix_arena_run_events_run_id", table_name="arena_run_events")
    op.drop_table("arena_run_events")
    op.drop_index("ix_arena_runs_started", table_name="arena_runs")
    op.drop_index("ix_arena_runs_status", table_name="arena_runs")
    op.drop_table("arena_runs")
