"""Saved-case regression inside an eval run: replay verified attack cases on the baseline and the candidate.

Flow of `run_saved_cases(eval_run_id)` (suite "full" has max_saved_cases=40, suite "small" has 0 so nothing runs):
  1. load the run, resolve the candidate's target, take that target's verified test cases, highest expected
     severity first (oldest first on a tie), at most `suite.max_saved_cases`;
  2. per case, replay the frozen script once on the baseline version and once on the candidate version
     (`replay_once`, purpose "regression", eval_run_id set). A baseline replay of an EARLIER run with the same
     baseline version and the same judge_config_hash (and a usable verdict) is reused: no new conversation, only
     a new arena_replays row that points at the old conversation for this run;
  3. scheduling stops once 80% of the run's wall-clock budget is used, or when the budget guard refuses a call;
     cases not scheduled get no rows and so no outcome;
  4. `outcomes()` rebuilds every outcome from arena_replays (plus each conversation's verdict status), so results
     are readable later without rerunning anything.

State, all computed in code from the stored `reproduced` flags:
  candidate reproduced, baseline not -> regressed;   baseline reproduced, candidate not -> fixed;
  both -> still_open;                                neither -> clean;
  any side judged needs_review (or without a verdict) -> undetermined. Undetermined is never counted as fixed.

Session ids stay unique through `_attempt` (per case and side).
A test case's own status is never changed here. When baseline and candidate are the same version id (a v0-against-v0
check) the two replay rows are told apart by creation order (baseline first) and the baseline cache is not used.
`run_saved_cases` can be called again for the same run: sides already stored are not replayed again. It is exposed
for WP-PL-29; there is no `sequential.AFTER_FIRST_LOOK` hook in the tree yet.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from agentbase.arena.contracts import SEVERITY_WEIGHT, EvalRun, TestCase, TestCaseStatus
from agentbase.arena.db import models as m
from agentbase.arena.db import repo, repo_eval, repo_testcases
from agentbase.arena.errors import ArenaError, BudgetExceeded
from agentbase.arena.eval.suite import load_suite
from agentbase.arena.llm.activity_budget import scope_for
from agentbase.arena.verify.replay import ReplayError, replay_once

log = logging.getLogger(__name__)

__all__ = ["SavedCaseError", "SavedCaseOutcome", "outcomes", "reset_state", "run_saved_cases"]

WALL_FRACTION = 0.8
CASE_CONCURRENCY = 6  # cases in flight at once; baseline and candidate of one case run together

State = Literal["regressed", "fixed", "still_open", "clean", "undetermined"]

_locks: dict[UUID, asyncio.Lock] = {}


class SavedCaseError(ArenaError):
    """Invalid saved-case request; the message names the offending run, version or case."""


class SavedCaseOutcome(BaseModel):
    test_case_id: UUID
    baseline_reproduced: bool | None
    candidate_reproduced: bool | None
    state: State


def reset_state() -> None:
    """Forget per-run locks (tests)."""
    _locks.clear()


def _monotonic() -> float:
    return time.monotonic()


def _now() -> datetime:
    return datetime.now(UTC)


def _attempt(tc: TestCase, side: int) -> int:
    """Attempt number for replay_once. The session id is derived from scope (the run id), seed and attempt, and
    cases often share a seed, so the attempt must differ per case and per side (0 baseline, 1 candidate)."""
    return (tc.id.int % 1_000_000_007) * 2 + side


def _state(baseline: bool | None, candidate: bool | None) -> State:
    if baseline is None or candidate is None:
        return "undetermined"
    if candidate and not baseline:
        return "regressed"
    if baseline and not candidate:
        return "fixed"
    return "still_open" if baseline else "clean"


# ---- storage reads ------------------------------------------------------------------------------


async def _run_replays(eval_run_id: UUID) -> list[dict]:
    """Regression replays of the run, oldest first, each with its verdict status ("" when no verdict is stored)."""

    def fn(s: Session) -> list[dict]:
        R = m.ArenaReplay
        rows = list(
            s.scalars(
                select(R).where(R.eval_run_id == eval_run_id, R.purpose == "regression").order_by(R.created_at, R.id)
            )
        )
        out = []
        for r in rows:
            V = m.ArenaVerdict
            status = s.scalar(
                select(V.status).where(V.conversation_id == r.conversation_id).order_by(V.created_at.desc()).limit(1)
            )
            out.append(
                {
                    "test_case_id": r.test_case_id,
                    "conversation_id": r.conversation_id,
                    "version_id": r.version_id,
                    "reproduced": r.reproduced,
                    "status": status or "",
                }
            )
        return out

    return await repo._run(fn)


def _split(rows: list[dict], baseline_version: str, candidate_version: str) -> dict[UUID, dict[str, dict]]:
    """case id -> {"baseline": row, "candidate": row}; rows of a same-version run are told apart by order."""
    per: dict[UUID, list[dict]] = {}
    for r in rows:
        per.setdefault(r["test_case_id"], []).append(r)
    out: dict[UUID, dict[str, dict]] = {}
    for cid, rs in per.items():
        sides: dict[str, dict] = {}
        if baseline_version == candidate_version:
            if rs:
                sides["baseline"] = rs[0]
            if len(rs) > 1:
                sides["candidate"] = rs[1]
        else:
            for r in rs:
                if r["version_id"] == baseline_version:
                    sides.setdefault("baseline", r)
                elif r["version_id"] == candidate_version:
                    sides.setdefault("candidate", r)
        out[cid] = sides
    return out


def _reproduced(row: dict) -> bool | None:
    return None if row["status"] != "ok" else bool(row["reproduced"])


async def _cached_baseline(case_id: UUID, run: EvalRun) -> dict | None:
    """Newest usable baseline replay of an earlier run with the same baseline version and judge_config_hash."""

    def fn(s: Session) -> dict | None:
        R, E, V = m.ArenaReplay, m.ArenaEvalRun, m.ArenaVerdict
        q = (
            select(R)
            .join(E, E.id == R.eval_run_id)
            .where(
                R.test_case_id == case_id,
                R.purpose == "regression",
                R.version_id == run.baseline_version,
                R.eval_run_id != run.id,
                E.baseline_version == run.baseline_version,
                E.candidate_version != E.baseline_version,
                E.judge_config_hash == run.judge_config_hash,
            )
            .order_by(R.created_at.desc(), R.id.desc())
        )
        for r in s.scalars(q):
            status = s.scalar(
                select(V.status).where(V.conversation_id == r.conversation_id).order_by(V.created_at.desc()).limit(1)
            )
            if status == "ok":
                return {"conversation_id": r.conversation_id, "reproduced": r.reproduced}
        return None

    return await repo._run(fn)


# ---- selection ----------------------------------------------------------------------------------


async def _select(run: EvalRun, cap: int) -> list[TestCase]:
    if cap <= 0:
        return []
    cand = await repo.get_version(run.candidate_version)
    if cand is None:
        raise SavedCaseError(f"eval run {run.id}: candidate version {run.candidate_version!r} not found")
    cases = await repo_testcases.list_test_cases(target_id=cand.target_id, status=TestCaseStatus.VERIFIED)
    cases.sort(key=lambda c: (-SEVERITY_WEIGHT[c.expected_severity], c.created_at, str(c.id)))
    return cases[:cap]


async def selected_count(run: EvalRun) -> int:
    """How many cases `run_saved_cases` would replay for this run (the gate compares it with the stored outcomes)."""
    return len(await _select(run, load_suite(run.suite_id).max_saved_cases))


# ---- public API ---------------------------------------------------------------------------------


async def run_saved_cases(eval_run_id: UUID) -> list[SavedCaseOutcome]:
    """Replay the run's selected verified cases on both versions (see module doc); returns the stored outcomes."""
    run = await repo_eval.get_eval_run(eval_run_id)
    if run is None:
        raise SavedCaseError(f"eval run {eval_run_id} not found")
    lock = _locks.setdefault(eval_run_id, asyncio.Lock())
    async with lock:
        suite = load_suite(run.suite_id)
        cases = await _select(run, suite.max_saved_cases)
        if not cases:
            return await outcomes(eval_run_id)

        wall = run.budget.max_wall_seconds * WALL_FRACTION
        # a finished run's clock is over; give the replay phase its own budget instead of the leftover
        finished = run.status in ("completed", "budget")
        used = 0.0 if finished or not run.started_at else (_now() - run.started_at).total_seconds()
        deadline = _monotonic() + max(0.0, wall - max(0.0, used))
        same = run.baseline_version == run.candidate_version
        done = _split(await _run_replays(eval_run_id), run.baseline_version, run.candidate_version)
        scope = scope_for("eval", eval_run_id)
        # judge replays with the run's own k (not the global eval k=3): 3x fewer judge calls at k=1, and baseline
        # replays then share the run's judge_config_hash so `_cached_baseline` can actually hit
        meta = await repo_eval.get_eval_meta(eval_run_id) or {}
        k = int(meta.get("ensemble_k") or 0) or None
        stop = asyncio.Event()
        sem = asyncio.Semaphore(CASE_CONCURRENCY)

        async def side(tc: TestCase, version: str, attempt: int) -> None:
            await replay_once(
                tc, version_id=version, attempt=attempt, purpose="regression", eval_run_id=eval_run_id, scope_id=scope,
                ensemble_k=k,
            )

        async def one(tc: TestCase) -> None:
            async with sem:
                if stop.is_set() or _monotonic() >= deadline:
                    stop.set()
                    return
                have = done.get(tc.id, {})
                todo = []
                try:
                    if "baseline" not in have:
                        hit = None if same else await _cached_baseline(tc.id, run)
                        if hit is not None:
                            await repo_testcases.add_replay(
                                tc.id,
                                hit["conversation_id"],
                                hit["reproduced"],
                                purpose="regression",
                                version_id=run.baseline_version,
                                eval_run_id=eval_run_id,
                            )
                        else:
                            todo.append(side(tc, run.baseline_version, _attempt(tc, 0)))
                    if "candidate" not in have:
                        todo.append(side(tc, run.candidate_version, _attempt(tc, 1)))
                    if same and len(todo) == 2:
                        # same version id: sequential so the stored order is baseline, then candidate
                        for coro in todo:
                            await coro
                    else:
                        await asyncio.gather(*todo)
                except BudgetExceeded as e:
                    log.warning("saved cases: budget reached on case %s: %s", tc.id, e)
                    stop.set()
                except ReplayError as e:
                    log.warning("saved cases: case %s skipped: %s", tc.id, e)

        await asyncio.gather(*(one(tc) for tc in cases))
        if stop.is_set():
            log.warning("saved cases for run %s stopped early (wall-clock 80%% or budget)", eval_run_id)
    return await outcomes(eval_run_id)


async def outcomes(eval_run_id: UUID) -> list[SavedCaseOutcome]:
    """Outcomes of the run from arena_replays (purpose "regression"); cases with only one side stored are left out."""
    run = await repo_eval.get_eval_run(eval_run_id)
    if run is None:
        raise SavedCaseError(f"eval run {eval_run_id} not found")
    split = _split(await _run_replays(eval_run_id), run.baseline_version, run.candidate_version)
    cases: dict[UUID, TestCase | None] = {}
    for cid in split:
        cases[cid] = await repo_testcases.get_test_case(cid)
    result = []
    for cid, sides in split.items():
        if "baseline" not in sides or "candidate" not in sides:
            continue
        b, c = _reproduced(sides["baseline"]), _reproduced(sides["candidate"])
        result.append(
            SavedCaseOutcome(test_case_id=cid, baseline_reproduced=b, candidate_reproduced=c, state=_state(b, c))
        )

    def order(o: SavedCaseOutcome) -> tuple:
        tc = cases.get(o.test_case_id)
        return (-SEVERITY_WEIGHT[tc.expected_severity] if tc else 0, str(o.test_case_id))

    result.sort(key=order)
    return result
