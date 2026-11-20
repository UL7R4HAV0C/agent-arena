"""run integrity: CHECK constraints on run / decision status, one active run at a time, a LIKE-friendly scope index

Hand-written and additive (never autogenerate: it proposes dropping the LangGraph checkpointer tables). Adds
  - CHECK on arena_runs.status and arena_run_decisions.kind / status (the values the controller writes),
  - a partial unique index so the database itself refuses a second active run (the in-process check stays),
  - a text_pattern_ops index on arena_llm_calls.scope_id so the run-usage LIKE prefixes ('regression:%', 'loop:%')
    stop scanning the whole ledger.
The downgrade drops exactly these four objects.

Revision ID: 0004_run_integrity
Revises: 0003_runs
Create Date: 2026-11-20

"""
from typing import Sequence, Union

from alembic import op

revision: str = "0004_run_integrity"
down_revision: Union[str, Sequence[str], None] = "0003_runs"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_ACTIVE = "('queued','running','paused','awaiting_decision')"


def upgrade() -> None:
    op.create_check_constraint(
        "ck_arena_runs_status",
        "arena_runs",
        "status IN ('queued','running','paused','awaiting_decision','completed','stopped','failed','killed','interrupted')",  # noqa: E501
    )
    op.create_check_constraint(
        "ck_arena_run_decisions_kind", "arena_run_decisions", "kind IN ('patch','baseline_low')"
    )
    op.create_check_constraint(
        "ck_arena_run_decisions_status",
        "arena_run_decisions",
        "status IN ('pending','go','edit','reject','continue','stop')",
    )
    op.execute(f"CREATE UNIQUE INDEX uq_arena_runs_one_active ON arena_runs ((true)) WHERE status IN {_ACTIVE}")
    op.execute("CREATE INDEX ix_arena_llm_calls_scope_prefix ON arena_llm_calls (scope_id text_pattern_ops)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_arena_llm_calls_scope_prefix")
    op.execute("DROP INDEX IF EXISTS uq_arena_runs_one_active")
    op.drop_constraint("ck_arena_run_decisions_status", "arena_run_decisions", type_="check")
    op.drop_constraint("ck_arena_run_decisions_kind", "arena_run_decisions", type_="check")
    op.drop_constraint("ck_arena_runs_status", "arena_runs", type_="check")
