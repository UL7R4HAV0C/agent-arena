"""Postgres-backed LangGraph checkpointer, for stateful/multi-turn graphs.

Usage: `with get_checkpointer() as checkpointer: graph = builder.compile(checkpointer=checkpointer)`

PostgresSaver manages its own tables (checkpoints, checkpoint_writes,
checkpoint_migrations) via `.setup()`, separate from the Alembic-managed
app schema in db/models.py — no migration script needed for these.
"""

from collections.abc import Iterator
from contextlib import contextmanager

from langgraph.checkpoint.postgres import PostgresSaver

from agentbase.config import settings


@contextmanager
def get_checkpointer() -> Iterator[PostgresSaver]:
    # PostgresSaver connects via psycopg directly, not SQLAlchemy, so the
    # "+psycopg" driver segment in settings.database_url must be stripped.
    conn_string = settings.database_url.replace("postgresql+psycopg://", "postgresql://", 1)
    with PostgresSaver.from_conn_string(conn_string) as checkpointer:
        checkpointer.setup()
        yield checkpointer
