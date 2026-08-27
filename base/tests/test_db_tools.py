import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from agentbase.db.models import Account
from agentbase.db.session import get_readonly_session, get_session
from agentbase.db.tools import NonSelectQueryError, sql_query


def test_sql_query_rejects_non_select():
    with pytest.raises(NonSelectQueryError):
        sql_query.func("DELETE FROM accounts")


def test_sql_query_blocks_multi_statement_write_attempt():
    # Multi-statement queries are rejected outright by _assert_select_only,
    # before ever reaching the DB — this is the fix for the COMMIT-smuggling
    # bypass, where "SELECT 1; COMMIT; ..." cleared the old prefix-only check
    # and then escaped the transaction-level guard once COMMIT ran.
    with pytest.raises(NonSelectQueryError, match="Multi-statement"):
        sql_query.func("SELECT 1; DELETE FROM accounts;")


def test_sql_query_blocks_commit_smuggling():
    # The specific bypass payload from the finding: COMMIT would normally end
    # the transaction early, letting the CREATE TABLE run in a fresh
    # read-write transaction. The multi-statement check catches this before
    # it ever reaches the DB.
    with pytest.raises(NonSelectQueryError, match="Multi-statement"):
        sql_query.func("SELECT 1; COMMIT; CREATE TEMP TABLE _security_probe(x int);")


def test_readonly_connection_rejects_write_directly():
    # Exercises the connection-level guard directly (bypassing the tool's own
    # prefix/multi-statement checks), proving the read-only guarantee is
    # connection-scoped, not just enforced by sql_query's own checks.
    with get_readonly_session() as session, pytest.raises(DBAPIError, match="read-only transaction"):
        session.execute(text("DELETE FROM accounts"))


def test_sql_query_supports_bind_params():
    with get_session() as session:
        session.add(Account(account_id="SQLTEST-PARAMS", borrower_name="Params Test Borrower"))
        session.commit()

    try:
        rows = sql_query.func(
            "SELECT account_id, borrower_name FROM accounts WHERE account_id = :account_id",
            {"account_id": "SQLTEST-PARAMS"},
        )
        assert rows == [{"account_id": "SQLTEST-PARAMS", "borrower_name": "Params Test Borrower"}]
    finally:
        with get_session() as cleanup_session:
            cleanup_session.execute(text("DELETE FROM accounts WHERE account_id = 'SQLTEST-PARAMS'"))
            cleanup_session.commit()


def test_sql_query_truncates_to_max_rows():
    accounts = [Account(account_id=f"SQLTEST-MAXROWS-{i}", borrower_name=f"Borrower {i}") for i in range(5)]
    with get_session() as session:
        session.add_all(accounts)
        session.commit()

    try:
        rows = sql_query.func(
            "SELECT account_id FROM accounts WHERE account_id LIKE 'SQLTEST-MAXROWS-%'", max_rows=3
        )
        assert len(rows) == 4
        assert rows[-1] == {
            "_truncated": True,
            "_note": "Result set exceeds 3 rows; showing first 3.",
        }
    finally:
        with get_session() as cleanup_session:
            cleanup_session.execute(text("DELETE FROM accounts WHERE account_id LIKE 'SQLTEST-MAXROWS-%'"))
            cleanup_session.commit()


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
