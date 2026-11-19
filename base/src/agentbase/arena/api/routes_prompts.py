"""Prompt registry routes: GET /prompts lists registered prompts, POST /prompts/sync registers changed ones."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter

from agentbase.arena import prompt_registry as pr
from agentbase.arena.api.deps import ArenaRoute, api_error

router = APIRouter(prefix="/prompts", route_class=ArenaRoute)


@router.get("")
async def get_prompts() -> list[dict]:
    try:
        return await asyncio.to_thread(pr.list_registered)
    except Exception as exc:
        raise api_error(502, "PROMPT_REGISTRY_UNAVAILABLE", f"{type(exc).__name__}: {exc}") from exc


@router.post("/sync")
async def post_sync(dry_run: bool = False) -> dict:
    try:
        return await asyncio.to_thread(pr.sync_all, dry_run)
    except Exception as exc:
        raise api_error(502, "PROMPT_REGISTRY_UNAVAILABLE", f"{type(exc).__name__}: {exc}") from exc
