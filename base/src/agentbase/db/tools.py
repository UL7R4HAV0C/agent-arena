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
        result = session.execute(text(query))
        columns = result.keys()
        return [dict(zip(columns, row)) for row in result.fetchall()]
