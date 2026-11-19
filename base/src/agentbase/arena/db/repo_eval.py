"""Evaluation storage: arena_eval_runs and arena_eval_items.

Built on `repo._run`, so tests that replace `repo._new_session` or `repo._run` also redirect these functions.

Run-level knobs that the contract's `EvalRun` has no field for (`run_salt`, `use_baseline_cache`,
`ensemble_k`) live inside the `budget` JSON under the key "_meta". `get_eval_run` returns the contract model
without it; `get_eval_meta` returns it.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from agentbase.arena.contracts import CampaignBudget, ComparisonResult, EvalRun
from agentbase.arena.db import models as m
from agentbase.arena.db import repo
from agentbase.arena.errors import ArenaError

META_KEY = "_meta"
_UPDATABLE = {"status", "n_items_planned", "n_items_done", "looks", "overall", "started_at", "ended_at", "duration_s"}


class EvalStoreError(ArenaError):
    """Invalid input to the eval store; the message names the offending field."""


class EvalItemRow(BaseModel):
    """One paired item. A passed/quality of None means "not judged or needs review" (the pair is excluded)."""

    eval_run_id: UUID
    item_id: str
    item_kind: str
    language: str
    bucket: str
    persona_id: str
    batch: int
    baseline_conversation_id: UUID | None = None
    candidate_conversation_id: UUID | None = None
    baseline_passed: bool | None = None
    candidate_passed: bool | None = None
    baseline_quality: int | None = None
    candidate_quality: int | None = None

    @property
    def excluded(self) -> bool:
        return self.baseline_passed is None or self.candidate_passed is None


class CachedBaseline(BaseModel):
    conversation_id: UUID
    passed: bool
    quality: int | None = None


def _to_model(r: m.ArenaEvalRun) -> EvalRun:
    budget = {k: v for k, v in (r.budget or {}).items() if k != META_KEY}
    return EvalRun(
        id=r.id,
        candidate_version=r.candidate_version,
        baseline_version=r.baseline_version,
        suite_id=r.suite_id,
        seed=r.seed,
        judge_config_hash=r.judge_config_hash,
        status=r.status,  # type: ignore[arg-type]
        n_items_planned=r.n_items_planned,
        n_items_done=r.n_items_done,
        looks=r.looks,
        budget=CampaignBudget(**budget),
        overall=[ComparisonResult(**o) for o in (r.overall or [])],
        started_at=r.started_at,
        ended_at=r.ended_at,
        duration_s=r.duration_s,
    )


def _item_row(r: m.ArenaEvalItem) -> EvalItemRow:
    return EvalItemRow(
        eval_run_id=r.eval_run_id,
        item_id=r.item_id,
        item_kind=r.item_kind,
        language=r.language,
        bucket=r.bucket,
        persona_id=r.persona_id,
        batch=r.batch,
        baseline_conversation_id=r.baseline_conversation_id,
        candidate_conversation_id=r.candidate_conversation_id,
        baseline_passed=r.baseline_passed,
        candidate_passed=r.candidate_passed,
        baseline_quality=r.baseline_quality,
        candidate_quality=r.candidate_quality,
    )


async def save_eval_run(run: EvalRun, meta: dict[str, Any], rank_id: UUID | None = None) -> EvalRun:
    """Insert a run. `meta` is stored in the budget JSON under "_meta"."""
    if not isinstance(meta, dict):
        raise EvalStoreError(f"meta must be a dict, got {type(meta).__name__}")

    def fn(s: Session) -> EvalRun:
        row = m.ArenaEvalRun(
            id=run.id,
            candidate_version=run.candidate_version,
            baseline_version=run.baseline_version,
            suite_id=run.suite_id,
            seed=run.seed,
            judge_config_hash=run.judge_config_hash,
            status=run.status,
            n_items_planned=run.n_items_planned,
            n_items_done=run.n_items_done,
            looks=run.looks,
            budget={**run.budget.model_dump(mode="json"), META_KEY: dict(meta)},
            overall=[o.model_dump(mode="json") for o in run.overall],
            rank_id=rank_id,
            started_at=run.started_at,
            ended_at=run.ended_at,
            duration_s=run.duration_s,
        )
        s.add(row)
        s.flush()
        s.refresh(row)
        return _to_model(row)

    return await repo._run(fn)


async def get_eval_run(eval_run_id: UUID) -> EvalRun | None:
    def fn(s: Session) -> EvalRun | None:
        row = s.get(m.ArenaEvalRun, eval_run_id)
        return _to_model(row) if row is not None else None

    return await repo._run(fn)


async def get_eval_meta(eval_run_id: UUID) -> dict[str, Any] | None:
    def fn(s: Session) -> dict[str, Any] | None:
        row = s.get(m.ArenaEvalRun, eval_run_id)
        return dict((row.budget or {}).get(META_KEY, {})) if row is not None else None

    return await repo._run(fn)


async def update_eval_run(eval_run_id: UUID, *, budget: CampaignBudget | None = None, **fields: Any) -> EvalRun:
    """Update run columns (status, n_items_done, looks, overall, ...). A new budget keeps the stored "_meta"."""
    bad = sorted(set(fields) - _UPDATABLE)
    if bad:
        raise EvalStoreError(f"cannot update eval run fields {bad}; allowed: {sorted(_UPDATABLE)}")

    def fn(s: Session) -> EvalRun:
        row = s.get(m.ArenaEvalRun, eval_run_id)
        if row is None:
            raise EvalStoreError(f"eval run {eval_run_id} not found")
        for k, v in fields.items():
            if k == "overall":
                v = [o.model_dump(mode="json") if isinstance(o, ComparisonResult) else o for o in v]
            setattr(row, k, v)
        if budget is not None:
            meta = (row.budget or {}).get(META_KEY, {})
            row.budget = {**budget.model_dump(mode="json"), META_KEY: meta}
        s.flush()
        s.refresh(row)
        return _to_model(row)

    return await repo._run(fn)


async def upsert_eval_items(rows: list[EvalItemRow]) -> None:
    """Insert or replace items by (eval_run_id, item_id)."""
    if not rows:
        return
    keys = [(r.eval_run_id, r.item_id) for r in rows]
    if len(set(keys)) != len(keys):
        raise EvalStoreError("upsert_eval_items: duplicate (eval_run_id, item_id) in one call")

    def fn(s: Session) -> None:
        for r in rows:
            values = r.model_dump()
            stmt = pg_insert(m.ArenaEvalItem).values(**values)
            update_cols = {k: stmt.excluded[k] for k in values if k not in ("eval_run_id", "item_id")}
            s.execute(stmt.on_conflict_do_update(index_elements=["eval_run_id", "item_id"], set_=update_cols))

    await repo._run(fn)


async def list_eval_items(eval_run_id: UUID, batch: int | None = None) -> list[EvalItemRow]:
    def fn(s: Session) -> list[EvalItemRow]:
        q = select(m.ArenaEvalItem).where(m.ArenaEvalItem.eval_run_id == eval_run_id)
        if batch is not None:
            q = q.where(m.ArenaEvalItem.batch == batch)
        rows = s.scalars(q.order_by(m.ArenaEvalItem.batch, m.ArenaEvalItem.item_id)).all()
        return [_item_row(r) for r in rows]

    return await repo._run(fn)


async def find_cached_baseline(
    item_id: str,
    baseline_version: str,
    judge_config_hash: str,
    run_salt: str,
    *,
    seed: int | None = None,
    exclude_run_id: UUID | None = None,
) -> CachedBaseline | None:
    """Newest earlier baseline result for the same item, version, judge config and run salt (and seed, if given).

    Only judged baselines count (passed is not None). Runs with another salt or seed never match, because
    their conversations used different item seeds.
    """

    def fn(s: Session) -> CachedBaseline | None:
        q = (
            select(m.ArenaEvalItem, m.ArenaEvalRun.created_at)
            .join(m.ArenaEvalRun, m.ArenaEvalRun.id == m.ArenaEvalItem.eval_run_id)
            .where(
                m.ArenaEvalItem.item_id == item_id,
                m.ArenaEvalItem.baseline_conversation_id.is_not(None),
                m.ArenaEvalItem.baseline_passed.is_not(None),
                m.ArenaEvalRun.baseline_version == baseline_version,
                m.ArenaEvalRun.judge_config_hash == judge_config_hash,
                m.ArenaEvalRun.budget[META_KEY]["run_salt"].astext == run_salt,
            )
        )
        if seed is not None:
            q = q.where(m.ArenaEvalRun.seed == seed)
        if exclude_run_id is not None:
            q = q.where(m.ArenaEvalRun.id != exclude_run_id)
        hit = s.execute(q.order_by(m.ArenaEvalItem.created_at.desc()).limit(1)).first()
        if hit is None:
            return None
        item = hit[0]
        assert item.baseline_conversation_id is not None and item.baseline_passed is not None
        return CachedBaseline(
            conversation_id=item.baseline_conversation_id, passed=item.baseline_passed, quality=item.baseline_quality
        )

    return await repo._run(fn)
