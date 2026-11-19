"""Metrics routes: the arms-race curve (one point per attacker generation) and the dashboard summary."""

from __future__ import annotations

import json
import logging
from collections import Counter
from typing import Any

from fastapi import APIRouter

from agentbase.arena.api.deps import ArenaRoute
from agentbase.arena.db import repo, repo_metrics

log = logging.getLogger(__name__)

router = APIRouter(route_class=ArenaRoute)

ARMSRACE_KEY = "armsrace"


def _load_points(raw: str | None) -> list[dict[str, Any]]:
    """Valid points from arena_kv['armsrace']; a corrupt value or a row without an int generation is skipped."""
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except ValueError:
        log.warning("arena_kv['%s'] is not valid JSON; ignoring it", ARMSRACE_KEY)
        return []
    if not isinstance(data, list):
        log.warning("arena_kv['%s'] is not a list; ignoring it", ARMSRACE_KEY)
        return []
    points: dict[tuple[str, int], dict[str, Any]] = {}
    for p in data:
        if isinstance(p, dict) and "at" in p and "conversations" not in p:
            continue  # coach.evolve marker for plans that may never run; the loop writes the real point
        if isinstance(p, dict) and isinstance(p.get("generation"), int) and not isinstance(p["generation"], bool):
            points[(str(p.get("campaign_id")), p["generation"])] = p  # a repeated point: the latest write wins
        else:
            log.warning("skipping malformed armsrace point %r", p)
    return list(points.values())


def _pick(point: dict[str, Any], stats: dict, gens: dict[str, str]) -> dict[str, Any]:
    gen = point.get("campaign_generation", point["generation"])  # the loop's `generation` is loop-wide
    cid = point.get("campaign_id")
    mine = [st for (c, g), st in stats.items() if g == gen and (cid is None or str(c) == str(cid))]
    conversations = sum(st["conversations"] for st in mine)
    cases = set().union(*(st["cases"] for st in mine)) if mine else set()
    clusters = set().union(*(st["clusters"] for st in mine)) if mine else set()
    versions: Counter = sum((st["versions"] for st in mine), start=Counter())
    version = point.get("version")
    if not isinstance(version, str) or not version:
        version = sorted(versions.items(), key=lambda kv: (-kv[1], kv[0]))[0][0] if versions else ""
    gate = point.get("gate_status")
    if "gate_status" not in point:  # an explicit None means no gate ran this round
        gate = gens.get(version)
    return {
        "generation": point["generation"],
        "version": version,
        "conversations": conversations,
        "verified_failures": len(cases),
        "distinct_clusters": len(clusters),
        "attack_success_rate": round(len(cases) / conversations, 4) if conversations else 0.0,
        "gate_status": gate,
    }


@router.get("/metrics/arms-race")
async def arms_race() -> list[dict[str, Any]]:
    points = _load_points(await repo.kv_get(ARMSRACE_KEY))
    stats, gates = await repo_metrics.generation_stats()
    rows = [_pick(p, stats, gates) for p in points]
    rows.sort(key=lambda r: r["generation"])  # stable: equal generations keep write order
    return rows


@router.get("/metrics/summary")
async def summary() -> dict[str, Any]:
    out: dict[str, Any] = dict(await repo_metrics.summary_counts())
    out["throughput"] = await repo_metrics.throughput()
    return out
