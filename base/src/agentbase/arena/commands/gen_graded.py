"""`gen-graded [--n 200] [--template-fallback] [--seed N] [--force]`: create the conversations humans will label.

Writes kind "labelled" conversations to the database and data/graded_unlabelled.jsonl (transcripts only).
Exit codes: 0 ok; 1 invalid input, an existing output file without --force, or too few usable conversations.
"""

import argparse
import asyncio
import sys

from agentbase.arena.data import gen_graded
from agentbase.arena.errors import ArenaError


def run(args: argparse.Namespace) -> int:
    try:
        ids = asyncio.run(
            gen_graded.generate_graded(
                n=args.n, seed=args.seed, template_fallback=args.template_fallback, overwrite=args.force
            )
        )
    except ArenaError as e:
        print(f"gen-graded: {e}", file=sys.stderr)
        return 1
    print(f"created {len(ids)} conversations to label; transcripts in {gen_graded.out_path()}")
    return 0


def register(subparsers: "argparse._SubParsersAction") -> None:
    p = subparsers.add_parser("gen-graded", help="generate mixed-quality conversations for human labelling")
    p.add_argument("--n", type=int, default=200)
    p.add_argument("--template-fallback", action="store_true", help="build transcripts from templates, no LLM")
    p.add_argument("--seed", type=int, default=None, help="generator seed (default: the arena seed)")
    p.add_argument("--force", action="store_true", help="overwrite an existing graded_unlabelled.jsonl")
    p.set_defaults(handler=run)
