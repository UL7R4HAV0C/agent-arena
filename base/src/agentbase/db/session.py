"""SQLAlchemy engine/session setup: a normal read-write session for app use,
plus a separate connection-level read-only engine for tools like sql_query."""

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from agentbase.config import settings

engine = create_engine(settings.database_url, future=True)
SessionLocal = sessionmaker(bind=engine, future=True, expire_on_commit=False)


def get_session() -> Session:
    return SessionLocal()


# Separate engine whose connections default to a read-only transaction at the
# Postgres level, independent of anything the query text does (e.g. a
# smuggled COMMIT can't escape it into a fresh read-write transaction, unlike
# a per-statement "SET TRANSACTION READ ONLY"). Only sql_query should use
# this — everything else keeps using engine/SessionLocal/get_session() above.
readonly_engine = create_engine(
    settings.database_url,
    future=True,
    connect_args={"options": "-c default_transaction_read_only=on"},
)
ReadOnlySessionLocal = sessionmaker(bind=readonly_engine, future=True, expire_on_commit=False)


def get_readonly_session() -> Session:
    return ReadOnlySessionLocal()
