"""Admin routes: global kill switch and budget usage. Startup hook bootstraps targets, versions and the pool."""

from __future__ import annotations

import asyncio
import importlib
import logging

from fastapi import APIRouter

from agentbase.arena.api.deps import ArenaRoute, startup_bootstrap
from agentbase.arena.config import get_arena_settings
from agentbase.arena.db import repo
from agentbase.arena.llm.budget import get_budget_guard
from agentbase.arena.tracing import init_tracing

log = logging.getLogger(__name__)

KILL_KEY = "kill"

router = APIRouter(route_class=ArenaRoute)


def _killswitch():
    """The runner's kill switch (WP-PL-09) when it exists; it also drives the in-process asyncio.Event."""
    try:
        return importlib.import_module("agentbase.arena.runner.killswitch")
    except ImportError:
        return None


async def is_killed() -> bool:
    ks = _killswitch()
    if ks is not None:
        return await ks.is_killed()
    return await repo.kv_get(KILL_KEY) == "1"


@router.post("/admin/kill")
async def admin_kill() -> dict:
    ks = _killswitch()
    if ks is not None:
        await ks.kill()
    else:
        await repo.kv_set(KILL_KEY, "1")
    return {"killed": True}


@router.post("/admin/resume")
async def admin_resume() -> dict:
    ks = _killswitch()
    if ks is not None:
        await ks.resume()
    else:
        await repo.kv_set(KILL_KEY, "0")
    return {"killed": False}


_ROLES = ("agent", "attacker", "simulator", "judge", "coach", "patcher")


def _configured_roles(s) -> dict[str, dict[str, str]]:
    """Provider and model each role really uses now (fake mode runs every role on the scripted fake provider)."""
    if s.arena_llm_mode == "fake":
        return {r: {"provider": "fake", "model": "fake-1"} for r in _ROLES}
    return {r: {"provider": s.role_provider(r), "model": s.role_model(r)} for r in _ROLES}


@router.get("/admin/status")
async def admin_status() -> dict:
    s = get_arena_settings()
    return {
        "killed": await is_killed(),
        "budget_calls_per_hour": s.arena_budget_calls_per_hour,
        "llm_mode": s.arena_llm_mode,
        "roles": _configured_roles(s),
    }


@router.get("/admin/budget")
async def admin_budget(scope_id: str) -> dict:
    usage = await get_budget_guard().usage(scope_id)
    return {"scope_id": scope_id, **usage}


@router.get("/admin/budget/activities")
async def admin_budget_activities() -> dict:
    from agentbase.arena.llm import activity_budget

    return await asyncio.to_thread(activity_budget.current_summary)


async def _startup() -> None:
    await asyncio.to_thread(init_tracing, "arena")  # sync MLflow client: keep it off the event loop
    await startup_bootstrap()
    try:
        pool = importlib.import_module("agentbase.arena.runner.pool")
    except ImportError:
        return
    try:
        await pool.startup()
    except Exception:
        log.exception("runner pool startup failed")


router.add_event_handler("startup", _startup)
