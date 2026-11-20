"""Prompt registry routes.

  GET  /prompts               registered prompts (newest version of each) from MLflow
  GET  /prompts/sync-status   last sync, counts, last error, MLflow reachable now
  POST /prompts/sync          register every changed prompt now (idempotent: only a changed sha256 adds a version)
  GET  /prompts/{name}        full text on disk, plus every registered version with its text
The arena also syncs once at startup and retries every 30 s while MLflow is unreachable.
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter

from agentbase.arena import prompt_registry as pr
from agentbase.arena.api.deps import ArenaRoute, api_error
from agentbase.arena.config import get_arena_settings

router = APIRouter(prefix="/prompts", route_class=ArenaRoute)


@router.get("")
async def get_prompts() -> list[dict]:
    try:
        return await asyncio.to_thread(pr.list_registered)
    except Exception as exc:
        raise api_error(502, "PROMPT_REGISTRY_UNAVAILABLE", f"{type(exc).__name__}: {exc}") from exc


@router.get("/sync-status")
async def get_sync_status() -> dict:
    return await asyncio.to_thread(pr.sync_status)


@router.post("/sync")
async def post_sync(dry_run: bool = False) -> dict:
    try:
        report = await asyncio.to_thread(pr.sync_all, dry_run)
    except Exception as exc:
        raise api_error(502, "PROMPT_REGISTRY_UNAVAILABLE", f"{type(exc).__name__}: {exc}") from exc
    if not dry_run:
        pr._sync_state["trigger"] = "api"
    return report


@router.get("/{name}")
async def get_prompt(name: str) -> dict:
    out = await asyncio.to_thread(pr.get_prompt, name)
    if out is None:
        raise api_error(404, "NOT_FOUND", f"prompt {name!r} is not on disk or in the registry")
    return out


async def _startup() -> None:
    if get_arena_settings().arena_llm_mode != "fake":  # tests and the keyless demo never talk to MLflow
        pr.start_background_sync()


router.add_event_handler("startup", _startup)
