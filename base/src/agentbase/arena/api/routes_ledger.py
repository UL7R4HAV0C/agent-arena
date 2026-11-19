"""GET /admin/ledger: the per-call LLM ledger (arena_llm_calls), newest first, with totals over the same filter."""

from __future__ import annotations

from fastapi import APIRouter, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from agentbase.arena.api.deps import ArenaRoute
from agentbase.arena.db import models as m
from agentbase.arena.db import repo
from agentbase.arena.llm.activity_budget import activity_of

router = APIRouter(prefix="/admin", route_class=ArenaRoute)


@router.get("/ledger")
async def get_ledger(activity: str | None = None, limit: int = Query(100, ge=1, le=500)) -> dict:
    def fn(s: Session) -> dict:
        C = m.ArenaLlmCall
        cond = []
        if activity:
            esc = activity.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            cond = [or_(C.scope_id == activity, C.scope_id.like(esc + ":%", escape="\\"))]
        rows = s.scalars(select(C).where(*cond).order_by(C.created_at.desc(), C.id.desc()).limit(limit)).all()
        calls, tin, tout = s.execute(
            select(
                func.count(), func.coalesce(func.sum(C.input_tokens), 0), func.coalesce(func.sum(C.output_tokens), 0)
            ).where(*cond)
        ).one()
        return {
            "items": [
                {
                    "ts": r.created_at.isoformat(),
                    "role": r.role,
                    "provider": r.provider,
                    "model": r.model,
                    "activity": activity_of(r.scope_id) or r.scope_id.split(":", 1)[0],
                    "tokens_in": r.input_tokens,
                    "tokens_out": r.output_tokens,
                    "latency_ms": r.latency_ms,
                    "cached": False,  # arena_llm_calls has no cache column
                }
                for r in rows
            ],
            "totals": {"calls": int(calls), "tokens_in": int(tin), "tokens_out": int(tout)},
        }

    return await repo._run(fn)
