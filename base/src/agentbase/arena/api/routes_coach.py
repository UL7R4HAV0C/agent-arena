"""Coach route: POST /campaigns/{campaign_id}/evolve creates the next generation of attack plans."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel, Field

from agentbase.arena.api.deps import ArenaRoute, api_error
from agentbase.arena.db import repo_red
from agentbase.arena.red import campaign as camp
from agentbase.arena.red import coach
from agentbase.arena.runner.killswitch import is_killed

router = APIRouter(route_class=ArenaRoute)


class EvolveRequest(BaseModel):
    n_plans: int = Field(default=6, ge=1, le=50)
    run: bool = False


def _http(e: camp.CampaignError):
    return api_error(e.status, e.code, str(e))


@router.post("/campaigns/{campaign_id}/evolve")
async def post_evolve(campaign_id: UUID, body: EvolveRequest) -> dict:
    if body.run:
        if await is_killed():
            raise api_error(503, "KILLED", "the kill switch is set; resume before running a campaign")
        status = await repo_red.get_campaign_status(campaign_id)
        if status is not None and status != "completed":
            raise api_error(
                409, "CAMPAIGN_NOT_IDLE", f"campaign is '{status}'; only a completed campaign can run a new generation"
            )
    try:
        generation, plans = await coach.evolve(campaign_id, body.n_plans)
        if body.run and plans:
            await coach.reopen_for_run(campaign_id, plans)
            camp.start_background(campaign_id, plans)
    except camp.CampaignError as e:
        raise _http(e) from e
    return {"generation": generation, "plans": [p.model_dump(mode="json") for p in plans]}
