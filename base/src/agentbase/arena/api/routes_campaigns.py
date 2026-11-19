"""Campaign routes (Part 1, section 5.1): POST /campaigns, GET /campaigns/{id}, POST /campaigns/{id}/stop.

The evolve route belongs to the coach work package.
"""

from __future__ import annotations

import logging
from uuid import UUID

from fastapi import APIRouter

from agentbase.arena.api.deps import ArenaRoute, api_error
from agentbase.arena.red import campaign as camp
from agentbase.arena.runner.killswitch import is_killed

log = logging.getLogger(__name__)

router = APIRouter(route_class=ArenaRoute)


def _http(e: camp.CampaignError):
    return api_error(e.status, e.code, str(e))


@router.post("/campaigns", status_code=202)
async def post_campaign(spec: camp.CampaignSpec) -> dict:
    if await is_killed():
        raise api_error(503, "KILLED", "the kill switch is set; resume before starting a campaign")
    try:
        campaign_id, plans = await camp.create_campaign(spec)
    except camp.CampaignError as e:
        raise _http(e) from e
    camp.start_background(campaign_id, plans)
    return {"campaign_id": str(campaign_id), "planned_conversations": len(plans)}


@router.get("/campaigns/{campaign_id}")
async def get_campaign(campaign_id: UUID) -> dict:
    try:
        return await camp.campaign_status(campaign_id)
    except camp.CampaignError as e:
        raise _http(e) from e


@router.post("/campaigns/{campaign_id}/stop")
async def post_stop(campaign_id: UUID) -> dict:
    try:
        status = await camp.stop_campaign(campaign_id)
    except camp.CampaignError as e:
        raise _http(e) from e
    return {"status": status}  # the real status: 'stopped', or what an already-ended campaign had reached


async def _resume() -> None:
    try:
        n = await camp.resume_running()
        if n:
            log.info("resumed %d running campaign(s)", n)
    except Exception:
        log.exception("could not resume running campaigns")


router.add_event_handler("startup", _resume)
