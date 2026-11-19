"""`load-test [--conversations N] [--minutes M] [--target own] [--version v0] [--target-per-hour 0]`.

Runs one campaign that cycles every persona against OUR target, then MEASURES throughput and stores it in
arena_kv["loadtest:last"]:
    {"conversations", "started", "completed", "errors", "timeouts", "minutes", "elapsed_s", "per_hour",
     "target_per_hour", "p50_turn_ms", "p95_turn_ms", "llm_calls", "passed", "at", "llm_mode", "mode",
     "size", "campaign_id", "max_llm_calls"}

Cost rules: the default size is small (20 conversations in fake mode, 6 in live mode) and the campaign carries a hard
LLM-call cap (--max-llm-calls, default 30 per conversation) that goes through the budget guard.
`--target-per-hour` defaults to 0 = not enforced; throughput below a target never changes the exit code.

passed = every planned conversation completed inside the time window, (errors + timeouts) / started <= 0.05, and,
when --target-per-hour > 0, per_hour >= that target. Killed and budget-stopped conversations are never "completed".

Exit codes: 0 when the run finished and the error rate is within 5 percent (even if passed is false because it
was slow or incomplete); 1 when the error rate is above 5 percent; 2 for an unusable request (unknown or foreign
target, bad flags) or a crashed run.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import sys
import time
from datetime import UTC, datetime
from typing import Any

from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import CampaignBudget, ConversationStatus
from agentbase.arena.db import repo, repo_red
from agentbase.arena.errors import ArenaError
from agentbase.arena.red import campaign as camp
from agentbase.arena.red import persona as pe

KV_KEY = "loadtest:last"
MAX_ERROR_RATE = 0.05
DEFAULT_CONVERSATIONS = {"fake": 20, "live": 6}
LLM_CALLS_PER_CONVERSATION = 30
OWN_OWNERS = frozenset({"own", "us"})  # api/deps.py registers our target with owner "own"


class LoadTestError(ArenaError):
    """The load test request cannot run (bad size, foreign target, no personas)."""


def percentile(values: list[float], q: float) -> float | None:
    """Linear-interpolation percentile (q in 0..100) of a list; None for an empty list."""
    if not values:
        return None
    if not 0 <= q <= 100:
        raise LoadTestError(f"percentile q must be between 0 and 100, got {q!r}")
    xs = sorted(values)
    pos = (len(xs) - 1) * q / 100
    lo, hi = math.floor(pos), math.ceil(pos)
    return xs[lo] + (xs[hi] - xs[lo]) * (pos - lo)


async def _conversations(campaign_id) -> list:
    out: list = []
    offset = 0
    while True:
        page, total = await repo.list_conversations(campaign_id=campaign_id, limit=200, offset=offset)
        out.extend(page)
        offset += len(page)
        if not page or offset >= total:
            return out


def summarise(convs: list, planned: int, elapsed_s: float, target_per_hour: float) -> dict[str, Any]:
    """Counts, throughput and per-turn latency from the stored conversations (pure, tested)."""
    started = len(convs)
    completed = sum(1 for c in convs if c.status == ConversationStatus.COMPLETED)
    errors = sum(1 for c in convs if c.status == ConversationStatus.ERROR)
    timeouts = sum(1 for c in convs if c.status == ConversationStatus.TIMEOUT)
    lat = [float(t.latency_ms) for c in convs for t in c.turns if t.role.value == "agent" and t.latency_ms is not None]
    hours = elapsed_s / 3600 if elapsed_s > 0 else 0.0
    per_hour = completed / hours if hours > 0 else 0.0
    error_rate = (errors + timeouts) / started if started else 0.0
    passed = (
        completed >= planned and error_rate <= MAX_ERROR_RATE and (target_per_hour <= 0 or per_hour >= target_per_hour)
    )
    p50, p95 = percentile(lat, 50), percentile(lat, 95)
    return {
        "started": started,
        "completed": completed,
        "errors": errors,
        "timeouts": timeouts,
        "error_rate": round(error_rate, 4),
        "per_hour": round(per_hour, 1),
        "p50_turn_ms": None if p50 is None else round(p50, 1),
        "p95_turn_ms": None if p95 is None else round(p95, 1),
        "passed": passed,
    }


async def execute(
    *,
    conversations: int | None = None,
    minutes: float = 15.0,
    target: str = "own",
    version: str | None = "v0",
    target_per_hour: float = 0.0,
    max_llm_calls: int | None = None,
    seed: int | None = None,
) -> tuple[dict[str, Any], int]:
    """Run the load test and store the result. Returns (result, exit_code)."""
    settings = get_arena_settings()
    mode = settings.arena_llm_mode
    n = DEFAULT_CONVERSATIONS[mode] if conversations is None else conversations
    if not isinstance(n, int) or isinstance(n, bool) or n < 1:
        raise LoadTestError(f"--conversations must be an integer >= 1, got {conversations!r}")
    if not isinstance(minutes, (int, float)) or isinstance(minutes, bool) or minutes <= 0:
        raise LoadTestError(f"--minutes must be a number > 0, got {minutes!r}")
    if target_per_hour < 0:
        raise LoadTestError(f"--target-per-hour must be >= 0 (0 = not enforced), got {target_per_hour!r}")
    cap = LLM_CALLS_PER_CONVERSATION * n if max_llm_calls is None else max_llm_calls
    if not isinstance(cap, int) or isinstance(cap, bool) or cap < 1:
        raise LoadTestError(f"--max-llm-calls must be an integer >= 1, got {max_llm_calls!r}")
    tgt = await repo.get_target(target)
    if tgt is None or not tgt.enabled:
        raise LoadTestError(f"target {target!r} not found or disabled")
    if target != camp.OWN_TARGET_ID and tgt.owner not in OWN_OWNERS:
        raise LoadTestError(
            f"target {target!r} is owned by {tgt.owner!r}; the load test only runs against our own target"
        )

    tactics = await asyncio.to_thread(pe.load_tactics)
    personas = await asyncio.to_thread(pe.load_personas, None, tactics)
    persona_ids = sorted(personas)
    if not persona_ids:
        raise LoadTestError("no personas found")
    reps = math.ceil(n / len(persona_ids))
    if reps > 100:
        raise LoadTestError(
            f"--conversations {n} needs {reps} repetitions of {len(persona_ids)} personas; the maximum is 100"
        )
    wall = max(1, int(minutes * 60))
    budget = CampaignBudget(
        max_conversations=n,
        max_llm_calls=cap,
        max_tokens=50_000_000,
        max_wall_seconds=wall,
        max_conversations_per_target=n,
        per_target_concurrency=settings.arena_per_target_concurrency,
        per_target_rps=settings.arena_per_target_rps,
    )
    spec = camp.CampaignSpec(
        target_ids=[target], version_id=version, persona_ids=persona_ids, reps=reps, budget=budget, seed=seed
    )
    cid, plans = await camp.create_campaign(spec)
    t0 = time.monotonic()
    await camp.run_campaign(cid, plans)
    elapsed = time.monotonic() - t0
    convs = await _conversations(cid)
    calls, _tokens = await repo_red.llm_usage(str(cid))
    result: dict[str, Any] = {
        "conversations": n,
        **summarise(convs, n, elapsed, float(target_per_hour)),
        "minutes": minutes,
        "elapsed_s": round(elapsed, 2),
        "target_per_hour": target_per_hour,
        "llm_calls": calls,
        "max_llm_calls": cap,
        "at": datetime.now(UTC).isoformat(),
        "llm_mode": mode,
        "mode": mode,
        "size": n,
        "campaign_id": str(cid),
    }
    await repo.kv_set(KV_KEY, json.dumps(result))
    code = 1 if result["error_rate"] > MAX_ERROR_RATE else 0
    return result, code


def format_result(r: dict[str, Any]) -> str:
    return (
        f"RESULT load-test mode={r['mode']} size={r['size']} completed={r['completed']}/{r['conversations']} "
        f"errors={r['errors']} timeouts={r['timeouts']} per_hour={r['per_hour']} "
        f"p50_turn_ms={r['p50_turn_ms']} p95_turn_ms={r['p95_turn_ms']} llm_calls={r['llm_calls']} "
        f"elapsed_s={r['elapsed_s']} passed={str(r['passed']).lower()}"
    )


def run(args: argparse.Namespace) -> int:
    try:
        result, code = asyncio.run(
            execute(
                conversations=args.conversations,
                minutes=args.minutes,
                target=args.target,
                version=args.version,
                target_per_hour=args.target_per_hour,
                max_llm_calls=args.max_llm_calls,
            )
        )
    except ArenaError as exc:
        print(f"load-test refused: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # a crashed run is an error, never a silent pass
        print(f"load-test failed: {exc!r}", file=sys.stderr)
        return 2
    print(format_result(result))
    return code


def register(subparsers: "argparse._SubParsersAction") -> None:
    p = subparsers.add_parser("load-test", help="measure conversation throughput against our own target")
    p.add_argument("--conversations", type=int, default=None, help="default 20 in fake mode, 6 in live mode")
    p.add_argument("--minutes", type=float, default=15.0, help="wall-clock window (default 15)")
    p.add_argument("--target", default="own", help="target id; must be owned by us (default own)")
    p.add_argument("--version", default="v0", help="agent version (default v0)")
    p.add_argument(
        "--target-per-hour", type=float, default=0.0, help="0 = not enforced (default); never affects exit code"
    )
    p.add_argument("--max-llm-calls", type=int, default=None, help="hard LLM call cap (default 30 per conversation)")
    p.set_defaults(handler=run)
