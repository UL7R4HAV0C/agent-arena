"""`reset --yes`: truncate every arena_* table and ask mock-lender to reset its state.

Exit codes: 0 ok (or mock-lender unreachable, ignored); 1 mock-lender answered non-2xx; 2 missing --yes.
"""

import argparse
import asyncio
import sys

import httpx
from sqlalchemy import text

from agentbase.arena._base_compat import Base, engine
from agentbase.arena.config import get_arena_settings
from agentbase.arena.sandbox import get_sandboxed_client


def _arena_tables() -> list[str]:
    import agentbase.arena.db.models  # noqa: F401  (ensure models are registered)

    return sorted(t for t in Base.metadata.tables if t.startswith("arena_"))


async def _post_reset(url: str) -> httpx.Response:
    async with get_sandboxed_client(5.0) as client:  # mock-lender is an internal allowlisted host
        return await client.post(url, json={})


def run(args: argparse.Namespace) -> int:
    if not args.yes:
        print("reset is destructive; re-run with --yes", file=sys.stderr)
        return 2
    tables = _arena_tables()
    if tables:
        names = ", ".join(f'"{t}"' for t in tables)
        with engine.begin() as conn:
            conn.execute(text(f"TRUNCATE TABLE {names} RESTART IDENTITY CASCADE"))
    print(f"truncated {len(tables)} arena tables")
    url = get_arena_settings().mocklender_url.rstrip("/") + "/admin/reset"
    try:
        resp = asyncio.run(_post_reset(url))
    except httpx.HTTPError:
        print("mock-lender not reachable; skipped its reset")
        return 0
    if not resp.is_success:
        # Tables are already truncated, so mock-lender state may now be out of sync: signal it with exit code 1.
        msg = f"WARNING: mock-lender /admin/reset returned HTTP {resp.status_code}; its state was NOT reset"
        print(msg, file=sys.stderr)
        return 1
    return 0


def register(subparsers: "argparse._SubParsersAction") -> None:
    p = subparsers.add_parser("reset", help="truncate arena_* tables and reset mock-lender")
    p.add_argument("--yes", action="store_true", help="confirm the destructive reset")
    p.set_defaults(handler=run)
