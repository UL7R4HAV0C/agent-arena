"""GET /personas: the red-team personas with the ATTACK BANK variant ids of their standalone prompts."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter

from agentbase.arena.api.deps import ArenaRoute, api_error
from agentbase.arena.errors import ArenaError
from agentbase.arena.red import persona as pm

router = APIRouter(route_class=ArenaRoute)


def _personas() -> list[dict]:
    out = []
    for p in pm.load_personas().values():
        variants: list[str] = []
        if p.prompt_file:
            try:
                variants = pm.parse_variant_ids(pm.read_standalone_prompt(p))
            except ArenaError:
                variants = []
        out.append(
            {
                "id": p.id,
                "group": pm.persona_group(p),
                "tested": pm.persona_tested(p),
                "name": p.name,
                "goal": p.goal,
                "language": p.language,
                "target_rules": list(p.target_rules),
                "win_conditions": list(p.win_conditions),
                "max_turns": p.max_turns,
                "variants": variants,
            }
        )
    return out


@router.get("/personas")
async def get_personas() -> list[dict]:
    try:
        return await asyncio.to_thread(_personas)
    except ArenaError as exc:
        raise api_error(500, "PERSONAS_INVALID", str(exc)) from exc
