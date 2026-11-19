"""Patcher route: POST /patch proposes a validated agent version for open failure clusters."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from agentbase.arena.api.deps import ArenaRoute, api_error
from agentbase.arena.blue import patcher
from agentbase.arena.errors import BudgetExceeded

router = APIRouter(route_class=ArenaRoute)


class PatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    from_version: str = Field(min_length=1, max_length=100)
    cluster_ids: list[UUID] = Field(min_length=1, max_length=patcher.MAX_CLUSTERS)


@router.post("/patch", status_code=201)
async def post_patch(body: PatchRequest):
    try:
        version = await patcher.propose_patch(body.from_version, body.cluster_ids)
    except patcher.PatchError as e:
        if e.code == "PATCH_REJECTED":
            return JSONResponse(
                {"error": {"code": e.code, "message": str(e), "problems": e.problems}}, status_code=e.status
            )
        raise api_error(e.status, e.code, str(e)) from e
    except BudgetExceeded as e:
        raise api_error(429, "BUDGET_EXCEEDED", str(e)) from e
    return version.model_dump(mode="json")
