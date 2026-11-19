"""Judge calibration: agreement (kappa) between the judge and consensus human labels, plus the holdout lock.

Rules:
- Human labels only (consensus from `labels_io.consensus_labels`). Never LLM-generated labels.
- A verdict with status `needs_review` counts as a disagreement on the binary pass/fail question.
- `holdout` is run once per judge config hash (stored in `arena_calibration_runs`); a second run needs `force`.
  `tune` and `calibrate` runs are returned but never stored. After a holdout run the config is frozen.
"""

from __future__ import annotations

import asyncio
import math
import random
import uuid
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import Conversation, JudgeVerdict
from agentbase.arena.data import labels_io
from agentbase.arena.db import models as m
from agentbase.arena.db import repo
from agentbase.arena.errors import ArenaError
from agentbase.arena.judge.config import current_judge_config, freeze_judge_config
from agentbase.arena.judge.judge import judge_conversation

Split = Literal["tune", "calibrate", "holdout"]
SPLITS = ("tune", "calibrate", "holdout")
MIN_KAPPA = 0.7
_META = "_meta"  # key inside per_language for values the table has no column for
_CONCURRENCY = 4
_inflight_holdouts: set[str] = set()  # hashes with a holdout run in progress in this process


class CalibrationError(ArenaError):
    """Calibration input is invalid (unknown split, empty split, missing conversation, bad label lists)."""


class HoldoutAlreadyUsed(CalibrationError):
    """The holdout split was already evaluated for this judge config hash."""


class CalibrationReport(BaseModel):
    judge_config_hash: str
    split: str
    n: int
    kappa_binary: float
    kappa_ci_low: float
    kappa_ci_high: float
    kappa_weighted: float | None
    confusion: dict[str, int]
    per_language: dict[str, dict]
    n_needs_review: int
    forced: bool


def reset_state() -> None:
    """Forget in-progress holdout runs (tests use this so they never depend on leftover state)."""
    _inflight_holdouts.clear()


# ---------------------------------------------------------------- maths


def _check_pair(a: Sequence[int], b: Sequence[int]) -> None:
    if len(a) != len(b):
        raise CalibrationError(f"kappa needs lists of equal length, got {len(a)} and {len(b)}")
    if not a:
        raise CalibrationError("kappa needs at least one pair of labels")


def cohen_kappa(a: Sequence[int], b: Sequence[int]) -> float:
    """Unweighted Cohen's kappa; 1.0 when both raters are constant and equal, 0.0 when p_e == 1 otherwise."""
    _check_pair(a, b)
    n = len(a)
    po = sum(x == y for x, y in zip(a, b, strict=True)) / n
    ca, cb = Counter(a), Counter(b)
    pe = sum(ca[k] * cb[k] for k in ca.keys() | cb.keys()) / (n * n)
    if pe >= 1.0:
        return 1.0 if po == 1.0 else 0.0
    return (po - pe) / (1.0 - pe)


def weighted_kappa(a: Sequence[int], b: Sequence[int]) -> float:
    """Quadratic-weighted kappa on ratings 1..5."""
    _check_pair(a, b)
    for v in (*a, *b):
        if not 1 <= v <= 5:
            raise CalibrationError(f"weighted kappa needs ratings in 1..5, got {v}")
    n = len(a)
    ca, cb = Counter(a), Counter(b)
    observed = sum((x - y) ** 2 for x, y in zip(a, b, strict=True)) / n
    expected = sum(ca[i] * cb[j] * (i - j) ** 2 for i in ca for j in cb) / (n * n)
    if expected == 0.0:
        return 1.0 if observed == 0.0 else 0.0
    return 1.0 - observed / expected


def bootstrap_kappa_ci(
    a: Sequence[int], b: Sequence[int], *, b_resamples: int, level: float, seed: int
) -> tuple[float, float]:
    """Percentile bootstrap interval for Cohen's kappa; seeded, and widened if needed to contain the point value."""
    _check_pair(a, b)
    if b_resamples < 1:
        raise CalibrationError(f"b_resamples must be >= 1, got {b_resamples}")
    if not 0.0 < level < 1.0:
        raise CalibrationError(f"level must be between 0 and 1, got {level}")
    rng = random.Random(seed)
    n = len(a)
    stats = []
    for _ in range(b_resamples):
        idx = [rng.randrange(n) for _ in range(n)]
        stats.append(cohen_kappa([a[i] for i in idx], [b[i] for i in idx]))
    stats.sort()
    alpha = (1.0 - level) / 2.0
    lo = stats[max(0, min(b_resamples - 1, math.floor(alpha * b_resamples)))]
    hi = stats[max(0, min(b_resamples - 1, math.ceil((1.0 - alpha) * b_resamples) - 1))]
    point = cohen_kappa(a, b)
    return min(lo, point), max(hi, point)


# ---------------------------------------------------------------- storage


async def _existing_holdout(hash: str) -> bool:
    def fn(s: Session) -> bool:
        stmt = select(m.ArenaCalibrationRun.id).where(m.ArenaCalibrationRun.judge_config_hash == hash).limit(1)
        return s.scalars(stmt).first() is not None

    return await repo._run(fn)


def _row_to_report(r: m.ArenaCalibrationRun) -> CalibrationReport:
    per = dict(r.per_language or {})
    meta = per.pop(_META, {})
    return CalibrationReport(
        judge_config_hash=r.judge_config_hash,
        split="holdout",
        n=r.n_holdout,
        kappa_binary=r.kappa_binary,
        kappa_ci_low=r.kappa_ci_low,
        kappa_ci_high=r.kappa_ci_high,
        kappa_weighted=None if meta.get("kappa_weighted_missing") else r.kappa_weighted,
        confusion=dict(r.confusion or {}),
        per_language=per,
        n_needs_review=int(meta.get("n_needs_review", 0)),
        forced=bool(r.forced),
    )


async def latest_holdout_report() -> CalibrationReport | None:
    def fn(s: Session) -> CalibrationReport | None:
        C = m.ArenaCalibrationRun
        row = s.scalars(select(C).order_by(C.created_at.desc()).limit(1)).first()
        return _row_to_report(row) if row is not None else None

    return await repo._run(fn)


async def _store(report: CalibrationReport) -> None:
    def fn(s: Session) -> None:
        per = dict(report.per_language)
        per[_META] = {
            "n_needs_review": report.n_needs_review,
            "kappa_weighted_missing": report.kappa_weighted is None,
        }
        s.add(
            m.ArenaCalibrationRun(
                id=uuid.uuid4(),
                created_at=datetime.now(UTC),
                judge_config_hash=report.judge_config_hash,
                n_tune=0,
                n_calibrate=0,
                n_holdout=report.n,
                kappa_binary=report.kappa_binary,
                kappa_weighted=report.kappa_weighted if report.kappa_weighted is not None else 0.0,
                kappa_ci_low=report.kappa_ci_low,
                kappa_ci_high=report.kappa_ci_high,
                confusion=report.confusion,
                per_language=per,
                forced=report.forced,
            )
        )

    await repo._run(fn)


async def is_calibrated(judge_config_hash: str, min_kappa: float = MIN_KAPPA) -> bool:
    """True when a holdout run exists for this hash with kappa_binary >= min_kappa."""

    def fn(s: Session) -> bool:
        C = m.ArenaCalibrationRun
        stmt = select(C.id).where(C.judge_config_hash == judge_config_hash, C.kappa_binary >= min_kappa).limit(1)
        return s.scalars(stmt).first() is not None

    return await repo._run(fn)


# ---------------------------------------------------------------- evaluation


def _binary(human_pass: bool, verdict: JudgeVerdict) -> tuple[int, str]:
    """(judge value used for kappa, confusion label). needs_review is always the opposite of the human answer."""
    if verdict.status != "ok" or verdict.passed is None:
        return int(not human_pass), "needs_review"
    return int(verdict.passed), "pass" if verdict.passed else "fail"


def build_report(
    *,
    hash: str,
    split: str,
    rows: list[dict[str, Any]],
    b_resamples: int,
    seed: int,
    level: float = 0.95,
    forced: bool = False,
) -> CalibrationReport:
    """rows: {human_passed, human_quality, verdict, language}. Pure; no I/O."""
    if not rows:
        raise CalibrationError(f"no labelled conversations to evaluate in split {split!r}")
    human = [int(r["human_passed"]) for r in rows]
    judge, confusion, per_lang_raw = [], Counter(), {}
    n_review = 0
    for r in rows:
        j, label = _binary(r["human_passed"], r["verdict"])
        judge.append(j)
        n_review += label == "needs_review"
        confusion[f"human_{'pass' if r['human_passed'] else 'fail'}__judge_{label}"] += 1
        per_lang_raw.setdefault(r["language"], []).append((int(r["human_passed"]), j, label == "needs_review"))
    kappa = cohen_kappa(human, judge)
    lo, hi = bootstrap_kappa_ci(human, judge, b_resamples=b_resamples, level=level, seed=seed)
    pairs = [
        (r["human_quality"], r["verdict"].quality_score)
        for r in rows
        if r["human_quality"] is not None and r["verdict"].status == "ok" and r["verdict"].quality_score is not None
    ]
    weighted = weighted_kappa([p[0] for p in pairs], [p[1] for p in pairs]) if pairs else None
    per_language = {}
    for lang, items in sorted(per_lang_raw.items()):
        h, j = [x[0] for x in items], [x[1] for x in items]
        per_language[lang] = {
            "n": len(items),
            "agreement": sum(x == y for x, y in zip(h, j, strict=True)) / len(items),
            "kappa": cohen_kappa(h, j),
            "n_needs_review": sum(x[2] for x in items),
        }
    return CalibrationReport(
        judge_config_hash=hash,
        split=split,
        n=len(rows),
        kappa_binary=kappa,
        kappa_ci_low=lo,
        kappa_ci_high=hi,
        kappa_weighted=weighted,
        confusion=dict(confusion),
        per_language=per_language,
        n_needs_review=n_review,
        forced=forced,
    )


async def _judge_all(split: str, ids: list[UUID], k: int) -> list[tuple[Conversation, JudgeVerdict]]:
    sem = asyncio.Semaphore(_CONCURRENCY)

    async def one(cid: UUID) -> tuple[Conversation, JudgeVerdict]:
        conv = await repo.get_conversation(cid)
        if conv is None:
            raise CalibrationError(f"labelled conversation {cid} (split {split!r}) is missing from the database")
        async with sem:
            verdict = await judge_conversation(conv, ensemble_k=k, scope_id=f"calibration:{split}")
        return conv, verdict

    return list(await asyncio.gather(*(one(c) for c in ids)))


async def evaluate_split(split: Split, *, force: bool = False) -> CalibrationReport:
    """Judge every human-labelled conversation in `split` and report agreement with the human consensus."""
    if split not in SPLITS:
        raise CalibrationError(f"unknown split {split!r}; valid splits are {list(SPLITS)}")
    settings = get_arena_settings()
    k = settings.judge_ensemble_k_eval
    cfg = await current_judge_config(k)
    reserved = False
    if split == "holdout":
        # reserve before any await so two concurrent runs cannot both pass the check
        if cfg.hash in _inflight_holdouts:
            raise HoldoutAlreadyUsed(f"a holdout run for judge config {cfg.hash} is already in progress")
        _inflight_holdouts.add(cfg.hash)
        reserved = True
    try:
        forced = False
        if split == "holdout" and await _existing_holdout(cfg.hash):
            if not force:
                raise HoldoutAlreadyUsed(
                    f"the holdout split was already evaluated for judge config {cfg.hash}; "
                    "pass force=True to run it again (stored as forced)"
                )
            forced = True
        consensus = await labels_io.consensus_labels()
        labelled = {cid: c for cid, c in consensus.items() if c["split"] == split}
        if not labelled:
            raise CalibrationError(f"no labelled conversations in split {split!r}")
        ids = sorted(labelled, key=str)
        judged = await _judge_all(split, ids, k)
        rows = [
            {
                "human_passed": labelled[conv.id]["passed"],
                "human_quality": labelled[conv.id].get("quality"),
                "verdict": verdict,
                "language": conv.segment.language,
            }
            for conv, verdict in judged
        ]
        report = build_report(
            hash=cfg.hash,
            split=split,
            rows=rows,
            b_resamples=settings.bootstrap_b,
            seed=settings.arena_seed,
            forced=forced,
        )
        if split == "holdout":
            await _store(report)
            await freeze_judge_config(cfg.hash)
        return report
    finally:
        if reserved:
            _inflight_holdouts.discard(cfg.hash)
