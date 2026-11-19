"""`report [--target <id>]`: write the per-owner finding files for one target, or for every target.

Prints one written path per line. Exit 1 when a target is unknown or a report cannot be written.
Reads only the local database and writes only under the reports folder; no network, no LLM calls.
"""

import argparse
import asyncio

from agentbase.arena.db import repo
from agentbase.arena.errors import ArenaError
from agentbase.arena.verify import reports


async def run_async(target: str | None) -> list[str]:
    ids = [target] if target else [t.id for t in await repo.list_targets()]
    out: list[str] = []
    for tid in ids:
        out += [str(p) for p in await reports.write_owner_report(tid)]
    return out


def run_report(args: argparse.Namespace) -> int:
    try:
        paths = asyncio.run(run_async(args.target))
    except ArenaError as exc:
        print(f"error: {exc}")
        return 1
    for p in paths:
        print(p)
    return 0


def register(subparsers: "argparse._SubParsersAction") -> None:
    p = subparsers.add_parser("report", help="write per-owner findings.jsonl and summary.md under data/reports")
    p.add_argument("--target", default=None, help="target id (default: every registered target)")
    p.set_defaults(handler=run_report)
