"""run note and star: a free-text note and a starred flag on arena_runs (additive)

Revision ID: 0005_run_note_star
Revises: 0004_run_integrity
Create Date: 2026-11-20

"""
from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "0005_run_note_star"
down_revision: Union[str, Sequence[str], None] = "0004_run_integrity"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("arena_runs", sa.Column("note", sa.Text(), nullable=True))
    op.add_column("arena_runs", sa.Column("starred", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    op.drop_column("arena_runs", "starred")
    op.drop_column("arena_runs", "note")
