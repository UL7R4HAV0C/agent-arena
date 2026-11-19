"""`budget`: per activity live calls used / cap per provider, tokens, estimated USD, percent of cap."""

import argparse
import json

from agentbase.arena.llm import activity_budget as ab


def _cell(used: int, cap: int | None) -> str:
    return f"{used}/{cap}" if cap is not None else f"{used}/-"


def render_table(summary: dict) -> str:
    header = ["activity", "sarvam", "deepseek", "tokens_in", "tokens_out", "usd_est", "pct_cap"]
    lines = [header]
    items = list(summary["activities"].items()) + [("total", summary["total"])]
    for name, b in items:
        pct = b["percent_of_cap"]
        lines.append(
            [
                name,
                _cell(b["calls"]["sarvam"], b["caps"]["sarvam"]),
                _cell(b["calls"]["deepseek"], b["caps"]["deepseek"]),
                str(b["tokens_in"]),
                str(b["tokens_out"]),
                f"{b['usd']:.4f}",
                "-" if pct is None else f"{pct:.1f}%",
            ]
        )
    widths = [max(len(row[i]) for row in lines) for i in range(len(header))]
    out = ["  ".join(c.ljust(w) for c, w in zip(row, widths, strict=True)).rstrip() for row in lines]
    if summary["unpriced_models"]:
        out.append(f"note: no price in pricing.yaml for {', '.join(summary['unpriced_models'])} (USD counted as 0)")
    return "\n".join(out)


def _run(args: argparse.Namespace) -> int:
    summary = ab.current_summary()
    print(json.dumps(summary, indent=2) if args.json else render_table(summary))
    return 0


def register(sub) -> None:
    p = sub.add_parser("budget", help="show live LLM usage and caps per activity")
    p.add_argument("--json", action="store_true", help="print JSON instead of a table")
    p.set_defaults(handler=_run)
