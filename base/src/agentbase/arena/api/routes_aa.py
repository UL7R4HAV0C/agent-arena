"""GET /eval/aa?version= : the stored A/A test result of a version (404 when none was run)."""

from __future__ import annotations

from fastapi import APIRouter

from agentbase.arena.api.deps import ArenaRoute, api_error
from agentbase.arena.eval import aa

router = APIRouter(route_class=ArenaRoute)


@router.get("/eval/aa")
async def get_aa(version: str) -> dict:
    try:
        result = await aa.load_result(version)
    except aa.AAError as exc:
        raise api_error(500, "INTERNAL", str(exc)) from exc
    if result is None:
        raise api_error(404, "NOT_FOUND", f"no A/A result stored for version {version!r}")
    return result.model_dump(mode="json")
