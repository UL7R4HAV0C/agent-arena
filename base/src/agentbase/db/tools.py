from sqlalchemy import text

from agentbase.db.session import get_readonly_session
from agentbase.tools.registry import register_tool


class NonSelectQueryError(ValueError):
    pass


def _assert_select_only(query: str) -> None:
    stripped = query.strip().rstrip(";").lower()
    if not stripped.startswith("select"):
        raise NonSelectQueryError("Only SELECT statements are allowed through sql_query.")
    # Multi-statement queries are never legitimate for this tool, and a
    # smuggled statement (e.g. "SELECT 1; COMMIT; CREATE TABLE x(y int);")
    # would still pass the prefix check above while executing extra
    # statements as a batch. Reject any remaining ';' outright.
    if ";" in stripped:
        raise NonSelectQueryError("Multi-statement queries are not allowed through sql_query.")


@register_tool
def sql_query(query: str, params: dict | None = None, max_rows: int = 100) -> list[dict]:
    """Run a read-only SQL SELECT query against the app database and return matching rows as dicts.

    `params` are bind parameters for named placeholders (e.g. `:account_id`) in `query` —
    prefer this over string-interpolating values into the query text.
    Results are capped at `max_rows`; if the query would return more, the list is
    truncated to `max_rows` rows plus one trailing marker dict noting the truncation.
    """
    _assert_select_only(query)
    with get_readonly_session() as session:
        # Defense in depth: the connection itself defaults to a read-only
        # transaction (see get_readonly_session), so even a bypass of the
        # string-level checks above can't smuggle in a write — Postgres
        # rejects it at the connection level, not just per-statement.
        result = session.execute(text(query), params or {})
        columns = result.keys()
        rows = result.fetchmany(max_rows + 1)
        truncated = len(rows) > max_rows
        rows = rows[:max_rows]
        out = [dict(zip(columns, row)) for row in rows]
        if truncated:
            out.append(
                {
                    "_truncated": True,
                    "_note": f"Result set exceeds {max_rows} rows; showing first {max_rows}.",
                }
            )
        return out
