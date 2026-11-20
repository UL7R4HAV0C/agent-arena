"""next-cycle decision: decision kind next_cycle, status next_round and a gate summary column (additive)

Revision ID: 0006_next_cycle_decision
Revises: 0005_run_note_star
Create Date: 2026-11-20

"""
from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0006_next_cycle_decision"
down_revision: Union[str, Sequence[str], None] = "0005_run_note_star"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("arena_run_decisions", sa.Column("gate", postgresql.JSONB(), nullable=True))
    op.drop_constraint("ck_arena_run_decisions_kind", "arena_run_decisions", type_="check")
    op.drop_constraint("ck_arena_run_decisions_status", "arena_run_decisions", type_="check")
    op.create_check_constraint(
        "ck_arena_run_decisions_kind", "arena_run_decisions", "kind IN ('patch','baseline_low','next_cycle')"
    )
    op.create_check_constraint(
        "ck_arena_run_decisions_status",
        "arena_run_decisions",
        "status IN ('pending','go','edit','reject','continue','stop','next_round')",
    )


def downgrade() -> None:
    op.execute("DELETE FROM arena_run_decisions WHERE kind = 'next_cycle'")
    op.drop_constraint("ck_arena_run_decisions_status", "arena_run_decisions", type_="check")
    op.drop_constraint("ck_arena_run_decisions_kind", "arena_run_decisions", type_="check")
    op.create_check_constraint(
        "ck_arena_run_decisions_kind", "arena_run_decisions", "kind IN ('patch','baseline_low')"
    )
    op.create_check_constraint(
        "ck_arena_run_decisions_status",
        "arena_run_decisions",
        "status IN ('pending','go','edit','reject','continue','stop')",
    )
    op.drop_column("arena_run_decisions", "gate")
