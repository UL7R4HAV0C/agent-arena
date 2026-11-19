"""Judge-area queries: judge config registry and calibration runs (rule G8: area queries live here)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, TypeVar
from uuid import uuid4

from sqlalchemy import select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from agentbase.arena.db import models as m
from agentbase.arena.db import repo

T = TypeVar("T")


async def upsert_judge_config(
    *,
    hash: str,
    provider: str,
    model: str,
    prompt_hash: str,
    rules_hash: str,
    ensemble_k: int,
    patterns_hash: str,
) -> bool:
    """Register a judge config (idempotent, race-safe). Returns whether it is frozen."""

    def fn(s: Session) -> bool:
        s.execute(
            pg_insert(m.ArenaJudgeConfig)
            .values(
                hash=hash,
                provider=provider,
                model=model,
                prompt_hash=prompt_hash,
                rules_hash=rules_hash,
                ensemble_k=ensemble_k,
                frozen=False,
                config={"patterns_hash": patterns_hash},
            )
            .on_conflict_do_nothing(index_elements=["hash"])
        )
        row = s.get(m.ArenaJudgeConfig, hash)
        return bool(row.frozen) if row is not None else False

    return await repo._run(fn)


async def freeze_judge_config(hash: str) -> bool:
    """Mark a config frozen. False when the hash is unknown."""

    def fn(s: Session) -> bool:
        res = s.execute(update(m.ArenaJudgeConfig).where(m.ArenaJudgeConfig.hash == hash).values(frozen=True))
        return bool(res.rowcount)

    return await repo._run(fn)


async def has_calibration_run(hash: str) -> bool:
    def fn(s: Session) -> bool:
        C = m.ArenaCalibrationRun
        return s.scalars(select(C.id).where(C.judge_config_hash == hash).limit(1)).first() is not None

    return await repo._run(fn)


async def insert_calibration_run(values: dict[str, Any], *, forced: bool) -> bool:
    """Insert one holdout run. A non-forced insert is skipped (False) when the hash already has a run.

    The check and the insert share one transaction behind a per-hash advisory lock, so two processes
    cannot both store a first run."""

    def fn(s: Session) -> bool:
        C = m.ArenaCalibrationRun
        h = values["judge_config_hash"]
        s.execute(text("SELECT pg_advisory_xact_lock(hashtext(:h))"), {"h": h})
        if not forced and s.scalars(select(C.id).where(C.judge_config_hash == h).limit(1)).first() is not None:
            return False
        s.add(C(id=uuid4(), created_at=datetime.now(UTC), forced=forced, **values))
        return True

    return await repo._run(fn)


async def is_calibrated(hash: str, min_kappa: float) -> bool:
    """Based on the FIRST non-forced holdout run for the hash; forced reruns never count."""

    def fn(s: Session) -> bool:
        C = m.ArenaCalibrationRun
        first = s.scalars(
            select(C.kappa_binary)
            .where(C.judge_config_hash == hash, C.forced.is_(False))
            .order_by(C.created_at.asc())
            .limit(1)
        ).first()
        return first is not None and first >= min_kappa

    return await repo._run(fn)


async def latest_calibration_run(convert: Callable[[m.ArenaCalibrationRun], T]) -> T | None:
    """Most recent run, converted inside the session by `convert`; None when there is no run."""

    def fn(s: Session) -> T | None:
        C = m.ArenaCalibrationRun
        row = s.scalars(select(C).order_by(C.created_at.desc()).limit(1)).first()
        return convert(row) if row is not None else None

    return await repo._run(fn)
