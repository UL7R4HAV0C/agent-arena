from sqlalchemy import text

from agentbase.db.session import get_session
from agentbase.tools.registry import register_tool


class NonSelectQueryError(ValueError):
    pass


def _assert_select_only(query: str) -> None:
    stripped = query.strip().rstrip(";").lower()
    if not stripped.startswith("select"):
        raise NonSelectQueryError("Only SELECT statements are allowed through sql_query.")


@register_tool
def sql_query(query: str) -> list[dict]:
    """Run a read-only SQL SELECT query against the app database and return matching rows as dicts."""
    _assert_select_only(query)
    with get_session() as session:
        # Defense in depth: even if the string-level prefix check above is
        # bypassed (e.g. via multi-statement smuggling like
        # "SELECT 1; DROP TABLE accounts;", which still starts with "select"
        # but executes both statements as a batch when sent as an
        # unparameterized query through psycopg's simple-query protocol),
        # force Postgres itself to reject any write attempted inside this
        # transaction.
        session.execute(text("SET TRANSACTION READ ONLY"))
        result = session.execute(text(query))
        columns = result.keys()
        return [dict(zip(columns, row)) for row in result.fetchall()]
