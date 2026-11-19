"""`forge --spec <path> --key-out <path>`: create blind agent versions from a private spec.

Prints only the new version ids, sorted, one per line (never roles). Exit codes: 0 ok; 1 invalid spec or an op
that does not apply (nothing is left behind); 2 refused by a safety rule (key location, tracked spec, key exists).
"""

import argparse
import sys
from pathlib import Path

from agentbase.arena.config import get_arena_settings
from agentbase.arena.errors import ArenaError
from agentbase.arena.forge.forge import ForgeRefused, forge_set


def run(args: argparse.Namespace) -> int:
    root = Path(args.versions_root or get_arena_settings().arena_agent_versions_dir)
    try:
        key = forge_set(Path(args.spec), Path(args.key_out), root, allow_tracked_spec=args.allow_tracked_spec)
    except ForgeRefused as exc:
        print(f"forge refused: {exc}", file=sys.stderr)
        return 2
    except ArenaError as exc:
        print(f"forge: {exc}", file=sys.stderr)
        return 1
    for vid in sorted(key["versions"]):
        print(vid)
    return 0


def register(subparsers: "argparse._SubParsersAction") -> None:
    p = subparsers.add_parser("forge", help="forge blind agent versions from a private spec")
    p.add_argument("--spec", required=True, help="private spec yaml (keep it outside the repo)")
    p.add_argument("--key-out", required=True, help="sealed key json path (git-ignored or outside the repo)")
    p.add_argument("--versions-root", default=None, help="agent_versions directory (default from settings)")
    p.add_argument("--allow-tracked-spec", action="store_true", help="only for the shipped example spec")
    p.set_defaults(handler=run)
