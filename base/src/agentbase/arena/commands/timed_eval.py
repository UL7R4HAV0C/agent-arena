"""`timed-eval --version X [--baseline v0] [--suite NAME] [--batch-size 10] [--max-llm-calls 400] [--ensemble-k 1]`.

Times one TE-01 evaluation of a candidate against the baseline and stores the result in arena_kv["timedeval:last"]:
    {"version", "baseline", "suite", "eval_run_id", "status", "duration_s", "n_items_done", "looks", "llm_calls",
     "passed", "at", "llm_mode", "ceiling_s", "batch_size"}

1. Warm-up (not timed): an eval of the baseline against itself with the same seed, suite and batch size, so the
   baseline cache is filled for exactly the items the timed run will use.
2. Timed run: candidate against baseline; duration is wall clock around the whole run.

passed = status "completed" and duration_s < 1800. Cost rules: the default suite is chosen by ARENA_PROFILE, the batch
size defaults to 10 items per look (at most 3 looks), the judge ensemble defaults to k=1, and the run has a hard
LLM-call cap.

Exit codes: 0 when passed; 1 when the run finished but did not pass (budget stop, too slow); 2 for an unusable
request or a crashed run.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import CampaignBudget
from agentbase.arena.db import repo, repo_red
from agentbase.arena.errors import ArenaError
from agentbase.arena.eval import pipeline
from agentbase.arena.eval import sequential as seq
from agentbase.arena.eval.suite import default_suite_id
from agentbase.arena.llm.activity_budget import scope_for

KV_KEY = "timedeval:last"
CEILING_S = 1800
DEFAULT_BATCH = 10
DEFAULT_LLM_CALLS = 400
_TOKENS = 50_000_000


class TimedEvalError(ArenaError):
    """The timed evaluation request cannot run."""


@contextmanager
def batch_size_override(size: int) -> Iterator[None]:
    """Make execute_eval_run use `size` items per look for the duration of the block, then restore it."""
    original = seq.get_arena_settings
    patched = get_arena_settings().model_copy(update={"eval_batch_size": size})
    seq.get_arena_settings = lambda: patched
    try:
        yield
    finally:
        seq.get_arena_settings = original


def _budget(n_items: int, max_llm_calls: int) -> CampaignBudget:
    s = get_arena_settings()
    n = max(1, 2 * n_items)
    return CampaignBudget(
        max_conversations=n,
        max_llm_calls=max_llm_calls,
        max_tokens=_TOKENS,
        max_wall_seconds=s.eval_wall_seconds,
        max_conversations_per_target=n,
        per_target_concurrency=s.arena_per_target_concurrency,
        per_target_rps=s.arena_per_target_rps,
    )


async def execute(
    *,
    version: str,
    baseline: str = "v0",
    suite: str | None = None,
    batch_size: int = DEFAULT_BATCH,
    max_llm_calls: int = DEFAULT_LLM_CALLS,
    ensemble_k: int = 1,
    seed: int | None = None,
) -> tuple[dict[str, Any], int]:
    """Warm the baseline cache, time the candidate run and store the result. Returns (result, exit_code)."""
    for name, val in (("--batch-size", batch_size), ("--max-llm-calls", max_llm_calls), ("--ensemble-k", ensemble_k)):
        if not isinstance(val, int) or isinstance(val, bool) or val < 1:
            raise TimedEvalError(f"{name} must be an integer >= 1, got {val!r}")
    if not version.strip():
        raise TimedEvalError("--version must not be empty")
    suite = suite or default_suite_id()
    mode = get_arena_settings().arena_llm_mode
    with batch_size_override(batch_size):
        # planned items per run: capped by looks x batch; the budget covers baseline + candidate conversations
        looks = get_arena_settings().eval_max_looks
        n_items = batch_size * looks
        warm = await pipeline.create_eval_run(
            baseline, baseline, suite, seed, _budget(n_items, max_llm_calls), ensemble_k=ensemble_k
        )
        await seq.execute_eval_run(warm.id)  # untimed warm-up
        run = await pipeline.create_eval_run(
            version, baseline, suite, warm.seed, _budget(n_items, max_llm_calls), ensemble_k=ensemble_k
        )
        t0 = time.monotonic()
        final = await seq.execute_eval_run(run.id)
        duration = time.monotonic() - t0
    calls, _tokens = await repo_red.llm_usage(scope_for("eval", run.id))
    passed = final.status == "completed" and duration < CEILING_S
    result: dict[str, Any] = {
        "version": version,
        "baseline": baseline,
        "suite": suite,
        "eval_run_id": str(run.id),
        "status": final.status,
        "duration_s": round(duration, 2),
        "n_items_done": final.n_items_done,
        "looks": final.looks,
        "llm_calls": calls,
        "passed": passed,
        "at": datetime.now(UTC).isoformat(),
        "llm_mode": mode,
        "ceiling_s": CEILING_S,
        "batch_size": batch_size,
    }
    await repo.kv_set(KV_KEY, json.dumps(result))
    return result, 0 if passed else 1


def format_result(r: dict[str, Any]) -> str:
    return (
        f"RESULT timed-eval version={r['version']} mode={r['llm_mode']} status={r['status']} "
        f"duration_s={r['duration_s']} items={r['n_items_done']} looks={r['looks']} llm_calls={r['llm_calls']} "
        f"passed={str(r['passed']).lower()}"
    )


def run(args: argparse.Namespace) -> int:
    try:
        result, code = asyncio.run(
            execute(
                version=args.version,
                baseline=args.baseline,
                suite=args.suite or default_suite_id(),
                batch_size=args.batch_size,
                max_llm_calls=args.max_llm_calls,
                ensemble_k=args.ensemble_k,
            )
        )
    except ArenaError as exc:
        print(f"timed-eval refused: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"timed-eval failed: {exc!r}", file=sys.stderr)
        return 2
    print(format_result(result))
    return code


def register(subparsers: "argparse._SubParsersAction") -> None:
    p = subparsers.add_parser("timed-eval", help="time one candidate-vs-baseline evaluation (ceiling 1800 s)")
    p.add_argument("--version", required=True, help="candidate agent version")
    p.add_argument("--baseline", default="v0")
    p.add_argument("--suite", default=None, help="suite id from config/suites.yaml (default: chosen by ARENA_PROFILE)")
    p.add_argument("--batch-size", type=int, default=DEFAULT_BATCH, help="items per look (default 10)")
    p.add_argument("--max-llm-calls", type=int, default=DEFAULT_LLM_CALLS, help="hard LLM call cap per run")
    p.add_argument("--ensemble-k", type=int, default=1, help="judge ensemble size (default 1)")
    p.set_defaults(handler=run)
