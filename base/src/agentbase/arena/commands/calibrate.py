"""`calibrate [--split tune|calibrate|holdout] [--force]`: judge a labelled split and print kappa with its interval.

Exit codes: 0 when kappa_binary >= 0.7; 1 when below, or when the run is refused (holdout already used, empty split).
"""

import argparse
import asyncio
import sys

from agentbase.arena.errors import ArenaError
from agentbase.arena.judge import calibration


def format_report(r: calibration.CalibrationReport) -> str:
    weighted = "n/a" if r.kappa_weighted is None else f"{r.kappa_weighted:.3f}"
    lines = [
        f"split={r.split} n={r.n} judge_config={r.judge_config_hash}{' (forced)' if r.forced else ''}",
        f"kappa_binary={r.kappa_binary:.3f} 95% CI [{r.kappa_ci_low:.3f}, {r.kappa_ci_high:.3f}]",
        f"kappa_weighted={weighted} needs_review={r.n_needs_review}",
        "confusion: " + ", ".join(f"{k}={v}" for k, v in sorted(r.confusion.items())),
    ]
    for lang, d in r.per_language.items():
        lines.append(f"  {lang}: n={d['n']} agreement={d['agreement']:.2f} kappa={d['kappa']:.3f}")
    return "\n".join(lines)


def run(args: argparse.Namespace) -> int:
    try:
        report = asyncio.run(calibration.evaluate_split(args.split, force=args.force))
    except ArenaError as exc:
        print(f"calibrate refused: {exc}", file=sys.stderr)
        return 1
    print(format_report(report))
    return 0 if report.kappa_binary >= calibration.MIN_KAPPA else 1


def register(subparsers: "argparse._SubParsersAction") -> None:
    p = subparsers.add_parser("calibrate", help="kappa between the judge and human labels on one split")
    p.add_argument("--split", choices=list(calibration.SPLITS), default="tune")
    p.add_argument("--force", action="store_true", help="re-run holdout (stored as forced)")
    p.set_defaults(handler=run)
