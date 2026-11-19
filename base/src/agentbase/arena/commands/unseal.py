"""`unseal --key <path> [--rank-id <uuid>] [--predictions-file <path>]`: compare blind results with the sealed key.

Prints the version outcomes, each check and the found/missed planted failures. Exit 0 when every check passed,
1 when a check failed or an input is invalid, 2 when the predictions file does not match the published hash.
"""

import argparse
import asyncio
import sys
from pathlib import Path
from uuid import UUID

from agentbase.arena.errors import ArenaError
from agentbase.arena.forge.unseal import UnsealRefused, format_report, unseal


def run(args: argparse.Namespace) -> int:
    try:
        rank_id = UUID(args.rank_id) if args.rank_id else None
    except ValueError:
        print(f"unseal: --rank-id {args.rank_id!r} is not a UUID", file=sys.stderr)
        return 1
    preds = Path(args.predictions_file) if args.predictions_file else None
    try:
        report = asyncio.run(unseal(Path(args.key), rank_id, preds))
    except UnsealRefused as exc:
        print(f"unseal refused: {exc}", file=sys.stderr)
        return 2
    except ArenaError as exc:
        print(f"unseal: {exc}", file=sys.stderr)
        return 1
    print(format_report(report))
    return 0 if report.all_ok else 1


def register(subparsers: "argparse._SubParsersAction") -> None:
    p = subparsers.add_parser("unseal", help="compare blind rank and campaign results with the sealed key")
    p.add_argument("--key", required=True, help="sealed key json written by forge")
    p.add_argument("--rank-id", default=None, help="rank to use (default: latest completed rank covering the key)")
    p.add_argument(
        "--predictions-file", default=None, help="refuse unless its sha256 equals arena_kv predictions:<set>"
    )
    p.set_defaults(handler=run)
