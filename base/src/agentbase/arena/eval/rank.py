"""Ranking several candidate versions against one baseline, with honest tie information.

Flow of `start_rank(["v1", "v2", "v3"], "v0", "small", seed=7)`:
  1. One eval run per version is stored (queued) with the SAME seed, suite and baseline, all tagged with one
     `rank_id`. The pool is a pure function of (suite, seed), and baseline conversations are cached by
     (item, baseline, judge config, run salt), so the baseline is computed once and reused by later runs.
  2. A background task executes the runs in sequence (or `rank_parallelism` at a time, from suites.yaml).
     A run that fails is stored as failed and does not stop the others.
  3. `ranking(rank_id)` orders versions by candidate pass rate (descending). Two versions are `tied_with` each
     other when the bootstrap CI of their pass-rate difference on the items both runs judged includes 0 (or
     they share no judged item, in which case nothing can be said). A tied version gets the same `rank` as the
     versions it is tied with and `order_certain` is false: the listed order between them is only a display
     order, never a claim.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import numpy as np
import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import ComparisonResult, EvalRun
from agentbase.arena.db import models as m
from agentbase.arena.db import repo, repo_eval
from agentbase.arena.errors import ArenaError
from agentbase.arena.eval import clustering, pipeline, sequential
from agentbase.arena.eval.stats import paired_bootstrap

log = logging.getLogger(__name__)

_FINISHED = ("completed", "failed", "budget")
_tasks: set[asyncio.Task] = set()


class RankError(ArenaError):
    """Invalid ranking request or unknown rank id; the message names the offending field."""


def reset_state() -> None:
    """Forget background tasks (tests call this so they never depend on leftover state)."""
    _tasks.clear()


async def wait_idle() -> None:
    """Wait until every background rank task started in this process has finished."""
    while _tasks:
        await asyncio.gather(*list(_tasks), return_exceptions=True)


def rank_parallelism() -> int:
    """`rank_parallelism` from suites.yaml (default 1; anything invalid counts as 1)."""
    path = Path(get_arena_settings().arena_config_dir) / "suites.yaml"
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return 1
    v = data.get("rank_parallelism", 1) if isinstance(data, dict) else 1
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 1 else 1


# ---- database reads -----------------------------------------------------------------------------


async def runs_of_rank(rank_id: UUID) -> list[EvalRun]:
    def fn(s: Session) -> list[EvalRun]:
        R = m.ArenaEvalRun
        rows = s.scalars(select(R).where(R.rank_id == rank_id).order_by(R.created_at, R.id)).all()
        return [repo_eval._to_model(r) for r in rows]

    return await repo._run(fn)


# ---- starting a rank ----------------------------------------------------------------------------


def _check_versions(versions: Any) -> list[str]:
    if not isinstance(versions, list) or not versions:
        raise RankError("versions must be a non-empty list of version ids")
    for i, v in enumerate(versions):
        if not isinstance(v, str) or not v:
            raise RankError(f"versions[{i}] must be a non-empty string, got {v!r}")
    if len(set(versions)) != len(versions):
        raise RankError(f"versions must not repeat a version id: {versions}")
    return list(versions)


async def start_rank(
    versions: list[str],
    baseline_version: str,
    suite_id: str,
    seed: int | None = None,
    *,
    ensemble_k: int | None = None,
) -> tuple[UUID, list[UUID]]:
    """Store one queued run per version and execute them in the background; returns (rank_id, run ids in order)."""
    names = _check_versions(versions)
    root = get_arena_settings().arena_seed if seed is None else seed
    rank_id = uuid4()
    ids: list[UUID] = []
    for v in names:  # sequential: each create resolves versions, so a bad id fails before any task starts
        run = await pipeline.create_eval_run(
            v, baseline_version, suite_id, root, None, rank_id=rank_id, ensemble_k=ensemble_k
        )
        ids.append(run.id)
    task = asyncio.ensure_future(_execute_all(ids, rank_parallelism()))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return rank_id, ids


async def _execute_all(ids: list[UUID], parallelism: int) -> None:
    sem = asyncio.Semaphore(parallelism)

    async def one(run_id: UUID) -> None:
        async with sem:
            try:
                await sequential.execute_eval_run(run_id)
                await clustering.after_run(run_id)
            except Exception:  # execute_eval_run already stored status "failed"; the others still run
                log.exception("rank: eval run %s failed", run_id)

    await asyncio.gather(*(one(i) for i in ids))


# ---- reading a ranking --------------------------------------------------------------------------


def _overall(run: EvalRun, metric: str) -> ComparisonResult | None:
    return next((o for o in run.overall if o.metric == metric), None)


async def _passes(run_id: UUID) -> dict[str, int]:
    """item_id -> candidate pass (1/0) for every non-excluded item of the run."""
    return {r.item_id: int(bool(r.candidate_passed)) for r in await repo_eval.list_eval_items(run_id) if not r.excluded}


def _pair_seed(seed: int, a: str, b: str) -> int:
    lo, hi = sorted((a, b))
    return seed + int.from_bytes(hashlib.sha256(f"{lo}|{hi}".encode()).digest()[:4], "big")


def _tied(pa: dict[str, int], pb: dict[str, int], seed: int, va: str, vb: str) -> bool:
    shared = sorted(set(pa) & set(pb))
    if not shared:
        return True  # no common evidence: do not claim an order
    diffs = np.array([pa[i] - pb[i] for i in shared], dtype=float)
    s = get_arena_settings()
    _, lo, hi = paired_bootstrap(diffs, b=s.bootstrap_b, level=s.eval_ci_level, seed=_pair_seed(seed, va, vb))
    return lo <= 0.0 <= hi


async def ranking(rank_id: UUID) -> dict:
    """Current ranking of a rank id; status is "running" until every run has finished."""
    runs = await runs_of_rank(rank_id)
    if not runs:
        raise RankError(f"rank {rank_id} not found")
    status = "completed" if all(r.status in _FINISHED for r in runs) else "running"
    scored: list[tuple[EvalRun, ComparisonResult]] = []
    unranked: list[dict] = []
    for r in runs:
        pr = _overall(r, "pass_rate")
        if pr is None or pr.n_pairs == 0:
            unranked.append({"version": r.candidate_version, "run_status": r.status, "eval_run_id": str(r.id)})
        else:
            scored.append((r, pr))
    scored.sort(key=lambda t: (-t[1].candidate, t[0].candidate_version))
    passes = {r.candidate_version: await _passes(r.id) for r, _ in scored}
    seed = runs[0].seed
    tied: dict[str, list[str]] = {r.candidate_version: [] for r, _ in scored}
    for i, (ra, _) in enumerate(scored):
        for rb, _ in scored[i + 1 :]:
            va, vb = ra.candidate_version, rb.candidate_version
            if _tied(passes[va], passes[vb], seed, va, vb):
                tied[va].append(vb)
                tied[vb].append(va)
    seg_flags = await _flagged_segments([r.id for r, _ in scored])
    out = []
    for r, pr in scored:
        v = r.candidate_version
        better = sum(1 for r2, p2 in scored if p2.candidate > pr.candidate and r2.candidate_version not in tied[v])
        out.append(
            {
                "rank": better + 1,
                "version": v,
                "pass_rate": pr.candidate,
                "delta": pr.delta,
                "ci_low": pr.ci_low,
                "ci_high": pr.ci_high,
                "verdict": pr.verdict,
                "flagged_segments": seg_flags.get(r.id, []),
                "tied_with": sorted(tied[v]),
                "order_certain": not tied[v],
                "run_status": r.status,
                "eval_run_id": str(r.id),
            }
        )
    return {"status": status, "ranking": out, "unranked": unranked}


async def _flagged_segments(run_ids: list[UUID]) -> dict[UUID, list[str]]:
    def fn(s: Session) -> dict[UUID, list[str]]:
        S = m.ArenaSegmentResult
        rows = s.scalars(
            select(S).where(S.eval_run_id.in_(run_ids), S.flagged_regression.is_(True)).order_by(S.dimension, S.value)
        ).all()
        res: dict[UUID, list[str]] = {}
        for r in rows:
            res.setdefault(r.eval_run_id, []).append(f"{r.dimension}={r.value}")
        return res

    return await repo._run(fn) if run_ids else {}
