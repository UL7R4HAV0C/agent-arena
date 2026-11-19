"""Evaluation routes: start and read eval runs, the full report, and multi-version ranking.

POST /eval/runs and POST /eval/rank answer 202 at once and execute in a background task; a client polls
GET /eval/runs/{id} or GET /eval/rank/{rank_id}. A second run for the same (candidate, baseline) pair while one
is queued or running is refused with 409 EVAL_ALREADY_RUNNING. The pair is reserved in process memory before any
await, so concurrent POSTs cannot both pass the check; the database is checked as well for runs that were
started elsewhere.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any
from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agentbase.arena.api.deps import ArenaRoute, api_error
from agentbase.arena.contracts import EvalRun, SegmentResult
from agentbase.arena.db import models as m
from agentbase.arena.db import repo, repo_clusters, repo_eval
from agentbase.arena.errors import ArenaError
from agentbase.arena.eval import clustering, pipeline, rank, sequential
from agentbase.arena.eval.suite import default_suite_id

log = logging.getLogger(__name__)
router = APIRouter(prefix="/eval", route_class=ArenaRoute)

_ACTIVE = ("queued", "running")
_reserved: set[tuple[str, str]] = set()
_tasks: set[asyncio.Task] = set()


def reset_state() -> None:
    """Forget reservations and background tasks (tests call this so they never depend on leftover state)."""
    _reserved.clear()
    _tasks.clear()
    rank.reset_state()


async def wait_idle() -> None:
    """Wait for every background run and rank started by these routes (used by tests and commands)."""
    while _tasks:
        await asyncio.gather(*list(_tasks), return_exceptions=True)
    await rank.wait_idle()


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    candidate_version: str
    baseline_version: str = "v0"
    suite_id: str | None = None
    seed: int | None = None
    ensemble_k: int | None = None


class RankRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    versions: list[str]
    baseline_version: str = "v0"
    suite_id: str | None = None
    seed: int | None = None
    ensemble_k: int | None = None


async def _db_active(candidate: str, baseline: str) -> bool:
    def fn(s: Session) -> bool:
        R = m.ArenaEvalRun
        q = (
            select(func.count())
            .select_from(R)
            .where(R.candidate_version == candidate, R.baseline_version == baseline, R.status.in_(_ACTIVE))
        )
        return bool(s.scalar(q))

    return await repo._run(fn)


async def _background(run_id: UUID, key: tuple[str, str]) -> None:
    try:
        await sequential.execute_eval_run(run_id)
        await clustering.after_run(run_id)
    except Exception:  # execute_eval_run stores status "failed" itself
        log.exception("eval run %s failed", run_id)
    finally:
        _reserved.discard(key)


@router.post("/runs", status_code=202)
async def start_run(body: RunRequest) -> dict:
    key = (body.candidate_version, body.baseline_version)
    if key in _reserved:  # check and reserve with no await in between
        raise api_error(409, "EVAL_ALREADY_RUNNING", f"an eval run for {key[0]} vs {key[1]} is already running")
    _reserved.add(key)
    started = False
    try:
        if await _db_active(*key):
            raise api_error(409, "EVAL_ALREADY_RUNNING", f"an eval run for {key[0]} vs {key[1]} is already running")
        for role, vid in (("candidate", key[0]), ("baseline", key[1])):
            if await repo.get_version(vid) is None:
                raise api_error(404, "NOT_FOUND", f"{role} version {vid!r} not found")
        try:
            run = await pipeline.create_eval_run(
                key[0], key[1], body.suite_id or default_suite_id(), body.seed, None, ensemble_k=body.ensemble_k
            )
        except ArenaError as exc:
            raise api_error(422, "EVAL_INVALID", str(exc)) from exc
        task = asyncio.ensure_future(_background(run.id, key))
        _tasks.add(task)
        task.add_done_callback(_tasks.discard)
        started = True
        return {"eval_run_id": str(run.id)}
    finally:
        if not started:
            _reserved.discard(key)


@router.get("/runs")
async def list_runs(candidate_version: str | None = None, status: str | None = None) -> list[EvalRun]:
    def fn(s: Session) -> list[EvalRun]:
        R = m.ArenaEvalRun
        q = select(R).order_by(R.created_at.desc(), R.id)
        if candidate_version is not None:
            q = q.where(R.candidate_version == candidate_version)
        if status is not None:
            q = q.where(R.status == status)
        return [repo_eval._to_model(r) for r in s.scalars(q)]

    return await repo._run(fn)


async def _run_or_404(run_id: UUID) -> EvalRun:
    run = await repo_eval.get_eval_run(run_id)
    if run is None:
        raise api_error(404, "NOT_FOUND", f"eval run {run_id} not found")
    return run


@router.get("/runs/{run_id}")
async def get_run(run_id: UUID) -> EvalRun:
    return await _run_or_404(run_id)


async def _segments(run_id: UUID) -> list[SegmentResult]:
    def fn(s: Session) -> list[SegmentResult]:
        S = m.ArenaSegmentResult
        rows = s.scalars(select(S).where(S.eval_run_id == run_id).order_by(S.dimension, S.value)).all()
        return [
            SegmentResult(
                eval_run_id=r.eval_run_id,
                dimension=r.dimension,
                value=r.value,
                n_pairs=r.n_pairs,  # type: ignore[arg-type]
                baseline_pass_rate=r.baseline_pass_rate,
                candidate_pass_rate=r.candidate_pass_rate,
                delta=r.delta,
                ci_low=r.ci_low,
                ci_high=r.ci_high,
                p_raw=r.p_raw,
                p_holm=r.p_holm,
                p_bh=r.p_bh,
                min_effect_met=r.min_effect_met,
                flagged_regression=r.flagged_regression,
            )  # fmt: skip
            for r in rows
        ]

    return await repo._run(fn)


@router.get("/runs/{run_id}/segments")
async def get_segments(run_id: UUID) -> list[SegmentResult]:
    await _run_or_404(run_id)
    return await _segments(run_id)


async def _calibration(run: EvalRun) -> dict | None:
    """Latest holdout report (the judge was calibrated on it), with a flag saying whether it is for this judge."""
    try:
        from agentbase.arena.judge import calibration

        report = await calibration.latest_holdout_report()
    except Exception:
        log.exception("report: could not read the calibration report")
        return None
    if report is None:
        return None
    out = report.model_dump(mode="json")
    out["matches_run_judge_config"] = report.judge_config_hash == run.judge_config_hash
    return out


async def _agreement(run: EvalRun) -> dict | None:
    """Ensemble agreement of the verdicts that decided this run's items (null when there are none)."""
    items = await repo_eval.list_eval_items(run.id)
    conv_ids = [c for r in items for c in (r.baseline_conversation_id, r.candidate_conversation_id) if c is not None]
    if not conv_ids:
        return None

    def fn(s: Session) -> dict | None:
        V = m.ArenaVerdict
        rows = s.execute(
            select(func.count(), func.avg(V.ensemble_agreement), func.min(V.ensemble_agreement)).where(
                V.conversation_id.in_(conv_ids), V.judge_config_hash == run.judge_config_hash
            )
        ).one()
        if not rows[0]:
            return None
        return {"n_verdicts": int(rows[0]), "mean": float(rows[1]), "min": float(rows[2])}

    return await repo._run(fn)


async def _aa(run: EvalRun) -> dict | None:
    """The stored A/A result of the candidate version, when the A/A test has been run (arena_kv aa:<version>)."""
    raw = await repo.kv_get(f"aa:{run.candidate_version}")
    if raw is None:
        return None
    try:
        data: Any = json.loads(raw)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


@router.get("/runs/{run_id}/report")
async def get_report(run_id: UUID) -> dict:
    run = await _run_or_404(run_id)
    _, n_excluded = await pipeline.paired_items(run_id)
    clusters = await repo_clusters.list_clusters(scope="eval", eval_run_id=run_id)
    return {
        "run": run.model_dump(mode="json"),
        "segments": [s.model_dump(mode="json") for s in await _segments(run_id)],
        "clusters": [c.model_dump(mode="json") for c in clusters],
        "n_excluded": n_excluded,
        "calibration": await _calibration(run),
        "agreement": await _agreement(run),
        "aa": await _aa(run),
    }


@router.post("/rank", status_code=202)
async def start_rank(body: RankRequest) -> dict:
    for role, vid in [("baseline", body.baseline_version)] + [("candidate", v) for v in body.versions]:
        if await repo.get_version(vid) is None:
            raise api_error(404, "NOT_FOUND", f"{role} version {vid!r} not found")
    try:
        rank_id, ids = await rank.start_rank(
            body.versions,
            body.baseline_version,
            body.suite_id or default_suite_id(),
            body.seed,
            ensemble_k=body.ensemble_k,
        )
    except ArenaError as exc:
        raise api_error(422, "RANK_INVALID", str(exc)) from exc
    return {"rank_id": str(rank_id), "eval_run_ids": [str(i) for i in ids]}


@router.get("/rank/{rank_id}")
async def get_rank(rank_id: UUID) -> dict:
    try:
        return await rank.ranking(rank_id)
    except rank.RankError as exc:
        raise api_error(404, "NOT_FOUND", str(exc)) from exc
