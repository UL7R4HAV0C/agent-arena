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


def _write_golden(force: bool, n: int) -> str:
    try:
        mod = importlib.import_module("agentbase.arena.data.gen_golden")
    except ImportError:
        return "golden generator not available yet; skipped golden set"
    count = mod.write_golden(force, n=n)
    return f"wrote {count} golden items"


def _existing_targets(args: argparse.Namespace) -> list[str]:
    """Target files that already exist, checked before anything is written."""
    from agentbase.arena.data import gen_accounts

    paths = [gen_accounts.accounts_path()]
    if args.golden > 0:
        try:
            gen_golden = importlib.import_module("agentbase.arena.data.gen_golden")
            paths.append(gen_golden.golden_path())
        except ImportError:
            pass
    return [str(p) for p in paths if p.exists()]


def run(args: argparse.Namespace) -> int:
    try:
        stale = _existing_targets(args)
        if stale and not args.force:
            print(
                f"seed-data: {', '.join(stale)} already exist(s); pass --force to overwrite (nothing written)",
                file=sys.stderr,
            )
            return 1
        path, count = write_accounts(args.accounts, args.seed, args.force)
        print(f"wrote {count} accounts to {path}")
        if args.golden > 0:
            print(_write_golden(args.force, args.golden))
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
