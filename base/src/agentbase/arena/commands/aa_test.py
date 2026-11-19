"""`aa-test --version X [--n 20] [--suite small] [--replicates R] [--k 1]`: false-regression rate of a version
against itself. Every independent comparison is a full eval run, so keep --n small on live models.

Exit codes: 0 when the false-regression rate <= 0.05; 1 when above, or when the run is refused or fails.
"""

import argparse
import asyncio
import sys

from agentbase.arena.errors import ArenaError
from agentbase.arena.eval import aa
from agentbase.arena.eval.suite import default_suite_id


def format_report(r: aa.AAResult) -> str:
    return "\n".join(
        [
            f"version={r.version} suite={r.suite_id} mode={r.mode} comparisons={r.n_comparisons}"
            + (" (not independent)" if r.mode == "replicate_pairs" else ""),
            f"false_regressions={r.false_regressions} false_improvements={r.false_improvements}",
            f"rate={r.rate:.3f} 95% CI [{r.rate_ci_low:.3f}, {r.rate_ci_high:.3f}] target<={aa.TARGET_RATE} "
            f"met={r.target_met}",
            "verdicts: " + ", ".join(f"{k}={v}" for k, v in sorted(r.verdict_counts.items())),
        ]
    )


def run(args: argparse.Namespace) -> int:
    try:
        result = asyncio.run(
            aa.run_aa(
                args.version,
                n=args.n,
                suite_id=args.suite or default_suite_id(),
                replicates=args.replicates,
                ensemble_k=args.k,
            )
        )
    except ArenaError as exc:
        print(f"aa-test failed: {exc}", file=sys.stderr)
        return 1
    print(format_report(result))
    return 0 if result.rate <= aa.TARGET_RATE else 1


def register(subparsers: "argparse._SubParsersAction") -> None:
    p = subparsers.add_parser("aa-test", help="A/A test: false-regression rate of a version vs itself")
    p.add_argument("--version", required=True)
    p.add_argument("--n", type=int, default=20, help="independent comparisons (each is a full eval run)")
    p.add_argument("--suite", default=None)
    p.add_argument("--replicates", type=int, default=None, help="replicate-pairs mode: run the suite R times")
    p.add_argument("--k", type=int, default=1, help="judge ensemble size (default 1, cheapest)")
    p.set_defaults(handler=run)
