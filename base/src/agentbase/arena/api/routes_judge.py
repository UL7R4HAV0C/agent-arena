"""POST /judge: judge one stored conversation and return the verdict."""

from __future__ import annotations

import logging
from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel, Field

from agentbase.arena.api.deps import ArenaRoute, api_error
from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import JudgeVerdict
from agentbase.arena.db import repo

log = logging.getLogger(__name__)
router = APIRouter(route_class=ArenaRoute)


class JudgeRequest(BaseModel):
    conversation_id: UUID
    ensemble_k: int | None = Field(default=None, ge=1, le=9)


@router.post("/judge")
async def judge_route(body: JudgeRequest) -> JudgeVerdict:
    from agentbase.arena.judge.judge import judge_conversation

    conv = await repo.get_conversation(body.conversation_id)
    if conv is None:
        raise api_error(404, "NOT_FOUND", f"conversation {body.conversation_id} not found")
    k = body.ensemble_k or get_arena_settings().judge_ensemble_k_triage
    verdict = await judge_conversation(conv, ensemble_k=k, scope_id=f"judge-route:{conv.id}")
    try:
        from agentbase.arena.api import events

        await events.get_event_bus().publish(
            "verdict",
            {
                "conversation_id": str(conv.id),
                "campaign_id": str(conv.campaign_id) if conv.campaign_id else None,
                "verdict": verdict.model_dump(mode="json"),
            },
            conv.campaign_id,
        )
    except Exception:
        log.exception("could not publish verdict event for %s", conv.id)
    return verdict
