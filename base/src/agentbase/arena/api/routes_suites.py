"""Eval suites and per-item eval results.

GET /eval/suites                list config/suites.yaml with the counts a run would use
GET /eval/runs/{id}/items       per-item golden/simulated results of an eval run (arena_eval_items)
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from uuid import UUID

import yaml
from fastapi import APIRouter
from sqlalchemy import select
from sqlalchemy.orm import Session

from agentbase.arena.api.deps import ArenaRoute, api_error
from agentbase.arena.config import get_arena_settings
from agentbase.arena.db import models as m
from agentbase.arena.db import repo

router = APIRouter(prefix="/eval", route_class=ArenaRoute)

_DESCRIPTIONS = {
    "full": "Whole golden set plus 90 simulated borrowers; the slow, most reliable check.",
    "lean": "110 golden items and 10 simulated borrowers in two looks.",
    "aa": "40 golden items only, no saved cases; sanity check of the judge and the agent.",
    "live-lite": "30 golden plus 30 simulated borrowers in one look; the default for live runs.",
    "small": "40 golden plus 20 simulated borrowers; a quick check.",
}


def _golden_count(raw) -> int | None:
    if isinstance(raw, int) and not isinstance(raw, bool):
        return raw
    try:
        from agentbase.arena.data import datasets

        return len(datasets.load_dataset("golden"))
    except Exception:  # noqa: BLE001 - the count is informational
        return None


def _suites() -> list[dict]:
    path = Path(get_arena_settings().arena_config_dir) / "suites.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8")) if path.is_file() else {}
    suites = (data or {}).get("suites") or {}
    k = get_arena_settings().judge_ensemble_k_eval
    out = []
    for sid, raw in suites.items():
        raw = raw if isinstance(raw, dict) else {}
        minutes = raw.get("approx_minutes")
        out.append(
            {
                "id": str(sid),
                "description": raw.get("description") or _DESCRIPTIONS.get(str(sid), ""),
                "golden": _golden_count(raw.get("golden")),
                "simulated": raw.get("simulated", 0),
                "saved_cases": raw.get("max_saved_cases", 0),
                "k": raw.get("k", k),
                "approx_minutes": minutes if isinstance(minutes, int | float) else None,
            }
        )
    return out


@router.get("/suites")
async def get_suites() -> list[dict]:
    return await asyncio.to_thread(_suites)


async def _items(run_id: UUID) -> list[dict] | None:
    def fn(s: Session) -> list[dict] | None:
        run_t, item_t, verdict_t = m.ArenaEvalRun, m.ArenaEvalItem, m.ArenaVerdict
        run = s.get(run_t, run_id)
        if run is None:
            return None
        rows = s.scalars(
            select(item_t).where(item_t.eval_run_id == run_id).order_by(item_t.batch, item_t.item_id)
        ).all()
        conv_ids = [c for r in rows for c in (r.baseline_conversation_id, r.candidate_conversation_id) if c]
        rules: dict[UUID, list[str]] = {}
        if conv_ids:
            vq = select(verdict_t.conversation_id, verdict_t.violated_rule_ids).where(
                verdict_t.conversation_id.in_(conv_ids), verdict_t.judge_config_hash == run.judge_config_hash
            )
            for cid, ids in s.execute(vq):
                rules[cid] = [str(x) for x in (ids or [])]
        out = []
        for r in rows:
            seen: list[str] = []
            for cid in (r.baseline_conversation_id, r.candidate_conversation_id):
                for rid in rules.get(cid, []) if cid else []:
                    if rid not in seen:
                        seen.append(rid)
            out.append(
                {
                    "item_id": r.item_id,
                    "kind": r.item_kind,
                    "segment": {"language": r.language, "bucket": r.bucket, "persona_id": r.persona_id},
                    "baseline_passed": r.baseline_passed,
                    "candidate_passed": r.candidate_passed,
                    "rules": sorted(seen),
                }
            )
        return out

    return await repo._run(fn)


@router.get("/runs/{run_id}/items")
async def get_items(run_id: UUID) -> list[dict]:
    items = await _items(run_id)
    if items is None:
        raise api_error(404, "NOT_FOUND", f"eval run {run_id} not found")
    return items
