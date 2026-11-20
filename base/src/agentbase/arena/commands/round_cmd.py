"""`round-status --campaign ID` prints the frozen round table; `round-regression --campaign ID --version V` replays
the round's frozen scripts against version V and prints the summary and per-persona table.

`round-regression` calls the target and the judge (LLM spend, counted by the budget guard); use it deliberately.
Exit codes: 0 ok, 3 error.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from uuid import UUID

from agentbase.arena.errors import ArenaError


def _render(rows: list[dict], cols: list[str]) -> str:
    cells = [cols] + [[", ".join(v) if isinstance(v, list) else str(v) for v in (r[c] for c in cols)] for r in rows]
    widths = [max(len(row[i]) for row in cells) for i in range(len(cols))]
    return "\n".join("  ".join(c.ljust(w) for c, w in zip(row, widths, strict=True)).rstrip() for row in cells)


STATUS_COLS = ["persona_id", "conversation_id", "outcome", "severity", "violated_rule_ids", "verified"]
REGRESSION_COLS = ["persona_id", "before", "after", "kind", "severity_after", "violated_after"]


def render_status(table: list[dict]) -> str:
    return _render(table, STATUS_COLS)


def render_regression(result: dict) -> str:
    s = result["summary"]
    keys = ("fixed", "still_failing", "guard_ok", "newly_broken", "unknown", "review", "total")
    head = "  ".join(f"{k}={s[k]}" for k in keys)
    return head + "\n" + _render(result["table"], REGRESSION_COLS)


def _status(args: argparse.Namespace) -> int:
    from agentbase.arena.red import rounds

    try:
        table = asyncio.run(rounds.round_table(UUID(args.campaign)))
    except (ArenaError, ValueError) as e:
        print(f"error: {e}")
        return 3
    print(json.dumps(table, indent=2) if args.json else render_status(table))
    return 0


def _regression(args: argparse.Namespace) -> int:
    from agentbase.arena.red import rounds

    try:
        result = asyncio.run(rounds.run_round_regression(UUID(args.campaign), args.version))
    except (ArenaError, ValueError) as e:
        print(f"error: {e}")
        return 3
    print(json.dumps(result, indent=2) if args.json else render_regression(result))
    return 0


def register(sub) -> None:
    p = sub.add_parser("round-status", help="print the frozen round table of a campaign")
    p.add_argument("--campaign", required=True, help="campaign id of the round")
    p.add_argument("--json", action="store_true")
    p.set_defaults(handler=_status)
    p = sub.add_parser("round-regression", help="replay a round's frozen scripts against a version (spends LLM calls)")
    p.add_argument("--campaign", required=True, help="campaign id of the round")
    p.add_argument("--version", required=True, help="agent version id to test")
    p.add_argument("--json", action="store_true")
    p.set_defaults(handler=_regression)
