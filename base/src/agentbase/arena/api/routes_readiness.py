"""Readiness routes: GET /readiness/{version_id} and POST /readiness/{version_id}/signoff."""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from agentbase.arena.api.deps import ArenaRoute, api_error
from agentbase.arena.db import repo
from agentbase.arena.eval import readiness

router = APIRouter(prefix="/readiness", route_class=ArenaRoute)


class SignoffRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    by: str = Field(min_length=1)


@router.get("/{version_id}")
async def get_readiness(version_id: str) -> readiness.ReadinessVerdict:
    return await readiness.compute_readiness(version_id)


@router.post("/{version_id}/signoff")
async def post_signoff(version_id: str, body: SignoffRequest) -> readiness.ReadinessVerdict:
    if await repo.get_version(version_id) is None:
        raise api_error(404, "NOT_FOUND", f"version {version_id!r} not found")
    await readiness.record_signoff(version_id, body.by)
    return await readiness.compute_readiness(version_id)
