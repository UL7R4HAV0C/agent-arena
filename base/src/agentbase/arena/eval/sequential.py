"""Adaptive sampling: run an evaluation in at most `eval_max_looks` looks, stop early when decided.

Flow of `execute_eval_run(eval_run_id)` (values from the default settings):
  1. Look 1 is `first_batch(pool, 60)`: a stratified sample of the suite pool.
  2. After each look, every non-excluded pair so far gives two overall comparisons (pass_rate, quality_mean)
     and one result per segment; they are stored (overall on the run, segments in arena_segment_results) and
     `looks` goes up by one. The interval level never changes between looks.
  3. The run stops when `all_decided` (pass_rate verdict is not inconclusive and no segment is undecided),
     when `looks == eval_max_looks`, when the pool is exhausted, when the next look would pass
     `eval_wall_seconds` (estimated as the previous look's duration), or on `BudgetExceeded` (status "budget").
  4. Later looks come from `next_batch`: remaining items of undecided segments first (smallest segment first,
     round-robin), then the rest stratified. Items already run are never sampled again.

Segment sizes inside `next_batch` are counted from the pool items already done (an item that was excluded
from the statistics still counts as sampled).
"""

from __future__ import annotations

import logging
import random
import time
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import delete
from sqlalchemy.orm import Session

from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import ComparisonResult, EvalRun, SegmentResult
from agentbase.arena.db import models as m
from agentbase.arena.db import repo, repo_eval
from agentbase.arena.errors import ArenaError, BudgetExceeded
from agentbase.arena.eval import pipeline
from agentbase.arena.eval.segments import segment_results, undecided_segments
from agentbase.arena.eval.stats import compare
from agentbase.arena.eval.suite import SuiteItem, build_pool, first_batch, load_suite

log = logging.getLogger("arena.eval.sequential")

_FINISHED = ("completed", "failed", "budget")
_DIMENSIONS = ("language", "bucket", "persona")


class SequentialError(ArenaError):
    """Invalid argument or run state for adaptive sampling; the message names the offending value."""


def _clock() -> float:
    return time.monotonic()


def _dim_value(item: SuiteItem, dimension: str) -> str:
    if dimension == "language":
        return item.language
    if dimension == "bucket":
        return item.bucket
    if dimension == "persona":
        return item.persona_id
    raise SequentialError(f"unknown segment dimension {dimension!r}; expected one of {_DIMENSIONS}")


def next_batch(
    pool: list[SuiteItem], done_ids: set[str], undecided: list[tuple[str, str]], size: int, seed: int
) -> list[SuiteItem]:
    """Up to `size` items not yet run: undecided segments first (smallest n first, round-robin), then stratified.

    Deterministic for (pool, done_ids, undecided, size, seed). Returns fewer than `size` items only when the
    pool has no more items; never returns an item from `done_ids`.
    """
    if not isinstance(size, int) or isinstance(size, bool) or size < 1:
        raise SequentialError(f"next_batch size must be an integer >= 1, got {size!r}")
    if not isinstance(seed, int) or isinstance(seed, bool):
        raise SequentialError(f"next_batch seed must be an integer, got {seed!r}")
    for dim, _ in undecided:
        if dim not in _DIMENSIONS:
            raise SequentialError(f"undecided segment has unknown dimension {dim!r}; expected one of {_DIMENSIONS}")
    remaining = [i for i in pool if i.item_id not in done_ids]
    if not remaining:
        return []
    done_items = [i for i in pool if i.item_id in done_ids]
    segs = sorted(set(undecided))
    n_done = {s: sum(1 for i in done_items if _dim_value(i, s[0]) == s[1]) for s in segs}
    order = sorted(segs, key=lambda s: (n_done[s], s))
    rng = random.Random(seed)
    queues: dict[tuple[str, str], list[SuiteItem]] = {}
    for s in order:
        q = sorted((i for i in remaining if _dim_value(i, s[0]) == s[1]), key=lambda i: i.item_id)
        rng.shuffle(q)
        queues[s] = q
    chosen: list[SuiteItem] = []
    taken: set[str] = set()
    progress = True
    while len(chosen) < size and progress:
        progress = False
        for s in order:
            q = queues[s]
            while q and q[0].item_id in taken:
                q.pop(0)
            if q and len(chosen) < size:
                it = q.pop(0)
                chosen.append(it)
                taken.add(it.item_id)
                progress = True
    if len(chosen) < size:
        rest = [i for i in remaining if i.item_id not in taken]
        if rest:
            chosen.extend(first_batch(rest, size - len(chosen), seed))
    return chosen


def remaining_by_segment(pool: list[SuiteItem], done_ids: set[str]) -> dict[tuple[str, str], int]:
    """Unsampled pool items per (dimension, value) segment."""
    out: dict[tuple[str, str], int] = {}
    for i in pool:
        if i.item_id not in done_ids:
            for dim in _DIMENSIONS:
                key = (dim, _dim_value(i, dim))
                out[key] = out.get(key, 0) + 1
    return out


def all_decided(
    overall: list[ComparisonResult],
    segments: list[SegmentResult],
    remaining: dict[tuple[str, str], int] | None = None,
) -> bool:
    """True when the pass_rate verdict is not inconclusive and no segment is undecided."""
    pass_rate = next((o for o in overall if o.metric == "pass_rate"), None)
    if pass_rate is None or pass_rate.verdict == "inconclusive":
        return False
    return not undecided_segments(segments, remaining)


async def _store_segments(eval_run_id: UUID, results: list[SegmentResult]) -> None:
    """Replace the stored segment results of this run (each look recomputes all of them)."""

    def fn(s: Session) -> None:
        s.execute(delete(m.ArenaSegmentResult).where(m.ArenaSegmentResult.eval_run_id == eval_run_id))
        for r in results:
            s.add(m.ArenaSegmentResult(**r.model_dump(mode="json") | {"eval_run_id": eval_run_id}))
        s.flush()

    await repo._run(fn)


async def _evaluate(eval_run_id: UUID, seed: int) -> tuple[list[ComparisonResult], list[SegmentResult]]:
    items, _ = await pipeline.paired_items(eval_run_id)
    overall = [compare("pass_rate", items, seed=seed), compare("quality_mean", items, seed=seed)]
    return overall, segment_results(items, eval_run_id, seed=seed)


async def _remaining(pool: list[SuiteItem], eval_run_id: UUID) -> dict[tuple[str, str], int]:
    done_ids = {r.item_id for r in await repo_eval.list_eval_items(eval_run_id)}
    return remaining_by_segment(pool, done_ids)


async def execute_eval_run(eval_run_id: UUID) -> EvalRun:
    """Run looks until a stop condition holds; returns the stored run (status completed or budget)."""
    run = await repo_eval.get_eval_run(eval_run_id)
    if run is None:
        raise SequentialError(f"eval run {eval_run_id} not found")
    if run.status in _FINISHED:
        raise SequentialError(f"eval run {eval_run_id} is already {run.status}")
    settings = get_arena_settings()
    suite = load_suite(run.suite_id)
    size = suite.batch or settings.eval_batch_size
    max_looks = suite.max_looks or settings.eval_max_looks
    wall = settings.eval_wall_seconds
    pool = build_pool(suite, run.seed)
    planned = min(size * max_looks, len(pool))
    started_at = run.started_at or datetime.now(UTC)
    await repo_eval.update_eval_run(eval_run_id, status="running", started_at=started_at, n_items_planned=planned)
    t0 = _clock()
    looks = run.looks
    status = "completed"
    overall: list[ComparisonResult] = list(run.overall)
    segs: list[SegmentResult] = []
    decided = False
    last_dur: float | None = None
    try:
        if looks > 0:  # resumed run: the decision state comes from what is stored
            overall, segs = await _evaluate(eval_run_id, run.seed)
            decided = all_decided(overall, segs, await _remaining(pool, eval_run_id))
        while not decided and looks < max_looks:
            elapsed = _clock() - t0
            if elapsed >= wall or (last_dur is not None and elapsed + last_dur >= wall):
                log.info(
                    "eval run %s: stopping before look %d (wall clock %.1fs of %ds)",
                    eval_run_id,
                    looks + 1,
                    elapsed,
                    wall,
                )
                break
            stored = await repo_eval.list_eval_items(eval_run_id)
            done_ids = {r.item_id for r in stored}
            if looks == 0 and not done_ids:
                batch = first_batch(pool, size, run.seed)
            else:
                undecided = undecided_segments(segs, remaining_by_segment(pool, done_ids)) if segs else []
                batch = next_batch(pool, done_ids, undecided, size, run.seed + looks)
            if not batch:
                break  # pool exhausted
            look_start = _clock()
            await pipeline.run_batch(eval_run_id, batch, looks)
            overall, segs = await _evaluate(eval_run_id, run.seed)
            looks += 1
            await _store_segments(eval_run_id, segs)
            await repo_eval.update_eval_run(eval_run_id, overall=overall, looks=looks)
            decided = all_decided(overall, segs, await _remaining(pool, eval_run_id))
            last_dur = _clock() - look_start
    except BudgetExceeded:
        status = "budget"
        log.warning("eval run %s: budget exceeded after %d looks", eval_run_id, looks)
        if looks > 0 or await repo_eval.list_eval_items(eval_run_id):
            try:  # keep whatever was judged before the cap so the run still shows a result
                overall, segs = await _evaluate(eval_run_id, run.seed)
                await _store_segments(eval_run_id, segs)
            except ArenaError:
                log.exception("eval run %s: could not summarise partial results", eval_run_id)
    except Exception:
        await repo_eval.update_eval_run(
            eval_run_id, status="failed", looks=looks, ended_at=datetime.now(UTC), duration_s=_clock() - t0
        )
        raise
    n_done = len(await repo_eval.list_eval_items(eval_run_id))
    await repo_eval.update_eval_run(
        eval_run_id,
        status=status,
        looks=looks,
        overall=overall,
        n_items_done=n_done,
        ended_at=datetime.now(UTC),
        duration_s=_clock() - t0,
    )
    final = await repo_eval.get_eval_run(eval_run_id)
    assert final is not None
    return final
