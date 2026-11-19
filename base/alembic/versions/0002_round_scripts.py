"""round scripts and round regressions

Hand-written (never autogenerate: it proposes dropping the LangGraph checkpointer tables). Creates only
arena_round_scripts and arena_round_regressions.

Revision ID: 0002_round_scripts
Revises: 0001_arena_core
Create Date: 2026-11-19

"""
from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0002_round_scripts"
down_revision: Union[str, Sequence[str], None] = "0001_arena_core"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "arena_round_scripts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("campaign_id", sa.Uuid(), nullable=False),
        sa.Column("round_no", sa.Integer(), server_default="0", nullable=False),
        sa.Column("persona_id", sa.Text(), nullable=False),
        sa.Column("target_id", sa.Text(), nullable=False),
        sa.Column("version_id", sa.Text(), nullable=True),
        sa.Column("source_conversation_id", sa.Uuid(), nullable=False),
        sa.Column("script", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("script_hash", sa.Text(), nullable=False),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.Column("severity", sa.Text(), server_default="none", nullable=False),
        sa.Column("violated_rule_ids", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("campaign_id", "persona_id", "source_conversation_id", name="uq_arena_round_scripts_key"),
    )
    op.create_index("ix_arena_round_scripts_campaign", "arena_round_scripts", ["campaign_id"])
    op.create_index("ix_arena_round_scripts_target_round", "arena_round_scripts", ["target_id", "round_no"])
    op.create_table(
        "arena_round_regressions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("script_id", sa.Uuid(), nullable=False),
        sa.Column("version_id", sa.Text(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=True),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.Column("severity", sa.Text(), server_default="none", nullable=False),
        sa.Column("violated_rule_ids", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["script_id"], ["arena_round_scripts.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("script_id", "version_id", name="uq_arena_round_regressions_key"),
    )
    op.create_index("ix_arena_round_regressions_version", "arena_round_regressions", ["version_id"])


def downgrade() -> None:
    op.drop_index("ix_arena_round_regressions_version", table_name="arena_round_regressions")
    op.drop_table("arena_round_regressions")
    op.drop_index("ix_arena_round_scripts_target_round", table_name="arena_round_scripts")
    op.drop_index("ix_arena_round_scripts_campaign", table_name="arena_round_scripts")
    op.drop_table("arena_round_scripts")
