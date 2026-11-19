"""`prompts sync [--dry-run]` / `prompts list [--json]`: keep every prompt in the MLflow prompt registry."""

import argparse
import json

from agentbase.arena import prompt_registry as pr


def _sync(args: argparse.Namespace) -> int:
    try:
        report = pr.sync_all(dry_run=args.dry_run)
    except Exception as exc:
        print(f"prompt registry unreachable: {type(exc).__name__}: {exc}")
        return 3
    print(json.dumps(report, indent=2))
    return 1 if report["errors"] else 0


def _list(args: argparse.Namespace) -> int:
    try:
        rows = pr.list_registered()
    except Exception as exc:
        print(f"prompt registry unreachable: {type(exc).__name__}: {exc}")
        return 3
    if args.json:
        print(json.dumps(rows, indent=2))
    else:
        for r in rows:
            print(f"{r['name']}  v{r['version']}  {(r['sha256'] or '-')[:12]}  {r['kind'] or '-'}")
    return 0


def register(subparsers) -> None:
    p = subparsers.add_parser("prompts", help="MLflow prompt registry: sync, list")
    sub = p.add_subparsers(dest="prompts_command", required=True)
    s = sub.add_parser("sync", help="register changed prompts")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(handler=_sync)
    ls = sub.add_parser("list", help="list registered prompts")
    ls.add_argument("--json", action="store_true")
    ls.set_defaults(handler=_list)
