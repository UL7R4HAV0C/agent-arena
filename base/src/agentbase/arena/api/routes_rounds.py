"""Round routes: freeze a completed campaign as a round, run persona regression against a candidate version."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from agentbase.arena.api.deps import ArenaRoute, api_error
from agentbase.arena.errors import BudgetExceeded, Killed
from agentbase.arena.red import rounds

router = APIRouter(route_class=ArenaRoute)


class RegressionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version_id: str = Field(min_length=1)


def _wrap(e: rounds.RoundError):
    return api_error(e.status, e.code, str(e))


@router.post("/rounds/{campaign_id}/freeze")
async def freeze(campaign_id: UUID) -> dict:
    try:
        return {"saved": await rounds.freeze_round(campaign_id)}
    except rounds.RoundError as e:
        raise _wrap(e) from e


@router.post("/rounds/{campaign_id}/regression")
async def regression(campaign_id: UUID, body: RegressionRequest) -> dict:
    try:
        return await rounds.run_round_regression(campaign_id, body.version_id)
    except rounds.RoundError as e:
        raise _wrap(e) from e
    except Killed as e:
        raise api_error(409, "KILLED", str(e)) from e
    except BudgetExceeded as e:
        raise api_error(429, "BUDGET_EXCEEDED", str(e)) from e


@router.get("/rounds/{campaign_id}")
async def round_table(campaign_id: UUID) -> list[dict]:
    try:
        return await rounds.round_table(campaign_id)
    except rounds.RoundError as e:
        raise _wrap(e) from e


@router.get("/rounds/{campaign_id}/regression")
async def stored_regression(campaign_id: UUID, version_id: str) -> dict:
    out = await rounds.stored_regression(campaign_id, version_id)
    if out is None:
        raise api_error(404, "NOT_FOUND", f"no regression stored for campaign {campaign_id} on version '{version_id}'")
    return out
