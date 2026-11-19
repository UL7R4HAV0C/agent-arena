"""Promote route: POST /versions/{version_id}/promote, allowed only with a passing gate result for that version."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from agentbase.arena.api.deps import ArenaRoute, api_error
from agentbase.arena.blue import promote as promote_mod
from agentbase.arena.contracts import AgentVersion

router = APIRouter(route_class=ArenaRoute)


class PromoteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    gate_result_id: UUID


@router.post("/versions/{version_id}/promote")
async def post_promote(version_id: str, body: PromoteRequest) -> AgentVersion:
    try:
        return await promote_mod.promote(version_id, body.gate_result_id)
    except promote_mod.PromoteError as exc:
        raise api_error(exc.status, exc.code, str(exc)) from exc
