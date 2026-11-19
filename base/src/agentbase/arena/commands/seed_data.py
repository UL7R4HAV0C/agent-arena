"""`seed-data [--accounts 200] [--golden 150] [--seed N] [--force]`: write data/accounts.jsonl (and golden.jsonl).

Exit codes: 0 ok; 1 a target file exists and --force was not given, or input was invalid.
The golden step runs only when arena.data.gen_golden is importable; otherwise it is skipped with a note.
"""

import argparse
import importlib
import sys

from agentbase.arena.data.gen_accounts import AccountGenError, write_accounts
from agentbase.arena.errors import ArenaError

DEFAULT_SEED = 20261119


def _write_golden(force: bool) -> str:
    try:
        mod = importlib.import_module("agentbase.arena.data.gen_golden")
    except ImportError:
        return "golden generator not available yet; skipped golden set"
    count = mod.write_golden(force)
    return f"wrote {count} golden items"


def run(args: argparse.Namespace) -> int:
    try:
        path, count = write_accounts(args.accounts, args.seed, args.force)
        print(f"wrote {count} accounts to {path}")
        if args.golden > 0:
            print(_write_golden(args.force))
    except AccountGenError as e:
        print(f"seed-data: {e}", file=sys.stderr)
        return 1
    except ArenaError as e:
        print(f"seed-data: {e}", file=sys.stderr)
        return 1
    return 0


def register(subparsers: "argparse._SubParsersAction") -> None:
    p = subparsers.add_parser("seed-data", help="generate synthetic accounts and the golden set")
    p.add_argument("--accounts", type=int, default=200)
    p.add_argument("--golden", type=int, default=150)
    p.add_argument("--seed", type=int, default=DEFAULT_SEED, help="generator seed (default is fixed)")
    p.add_argument("--force", action="store_true", help="overwrite existing files")
    p.set_defaults(handler=run)
