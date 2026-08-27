import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from agentbase.db.tools import NonSelectQueryError, sql_query
from agentbase.db.models import Account
from agentbase.db.session import get_session


def test_sql_query_rejects_non_select():
    with pytest.raises(NonSelectQueryError):
        sql_query.func("DELETE FROM accounts")


def test_sql_query_blocks_multi_statement_write_attempt():
    # This query passes _assert_select_only (it starts with "select"), so it
    # exercises the DB-level "SET TRANSACTION READ ONLY" defense: Postgres
    # itself must reject the smuggled DELETE, not the prefix check.
    with pytest.raises(DBAPIError, match="read-only transaction"):
        sql_query.func("SELECT 1; DELETE FROM accounts;")


def test_sql_query_returns_rows():
    # sql_query opens its own session (its own DB connection/transaction) via
    # get_session(), so an insert only flush()'d on this session's transaction
    # is invisible to it under Postgres' READ COMMITTED isolation. Commit the
    # row so the tool's own session can see it, then clean up explicitly
    # afterward (a rollback here would no longer undo a committed insert).
    with get_session() as session:
        session.add(Account(account_id="SQLTEST-001", borrower_name="Query Test Borrower"))
        session.commit()

    try:
        rows = sql_query.func("SELECT account_id, borrower_name FROM accounts WHERE account_id = 'SQLTEST-001'")

        assert rows == [{"account_id": "SQLTEST-001", "borrower_name": "Query Test Borrower"}]
    finally:
        with get_session() as cleanup_session:
            cleanup_session.execute(text("DELETE FROM accounts WHERE account_id = 'SQLTEST-001'"))
            cleanup_session.commit()
