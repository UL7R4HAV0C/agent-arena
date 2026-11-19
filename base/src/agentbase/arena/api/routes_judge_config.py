"""GET /judge/config: the current judge config hash and whether it is frozen and calibrated."""

from __future__ import annotations

from fastapi import APIRouter

from agentbase.arena.api.deps import ArenaRoute
from agentbase.arena.config import get_arena_settings
from agentbase.arena.judge import calibration
from agentbase.arena.judge.config import current_judge_config

router = APIRouter(route_class=ArenaRoute)


@router.get("/judge/config")
async def judge_config() -> dict:
    # same k as calibration uses, so the hash matches the one the gate checks
    cfg = await current_judge_config(get_arena_settings().judge_ensemble_k_eval)
    return {
        "judge_config_hash": cfg.hash,
        "frozen": cfg.frozen,
        "calibrated": await calibration.is_calibrated(cfg.hash),
        "provider": cfg.provider,
        "model": cfg.model,
        "ensemble_k": cfg.ensemble_k,
    }
