"""GET /analytics/overview: cross-run aggregates for the analytics screen, all from stored rows.

A "verified failure" is a round script with outcome `failed` (an attack the judge failed and the replay confirmed).
`attempts` are the campaigns' attack conversations. Rates are null when there is nothing to divide by.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query

from agentbase.arena.api.deps import ArenaRoute
from agentbase.arena.db import repo_analytics, repo_runs

router = APIRouter(prefix="/analytics", route_class=ArenaRoute)


@router.get("/overview")
async def overview(limit: int = Query(default=50, ge=1, le=200)) -> dict:
    runs = await repo_runs.list_runs(limit)
    facts = await repo_analytics.run_facts(runs)
    rules: dict[str, dict[str, Any]] = {}
    personas: dict[str, dict[str, int]] = {}
    tactics: dict[str, dict[str, int]] = {}
    out_runs = []
    for r in runs:
        f = facts[r["id"]]
        failed_src = {sc["source_conversation_id"] for sc in f["scripts"] if sc["outcome"] == "failed"}
        for sc in f["scripts"]:
            if sc["outcome"] != "failed":
                continue
            for rule in sc["violated_rule_ids"]:
                e = rules.setdefault(rule, {"count": 0, "runs": set()})
                e["count"] += 1
                e["runs"].add(r["id"])
            personas.setdefault(sc["persona_id"], {"attempts": 0, "verified_failures": 0})["verified_failures"] += 1
        for at in f["attacks"]:
            personas.setdefault(at["persona_id"], {"attempts": 0, "verified_failures": 0})["attempts"] += 1
            for t in at["tactic_ids"]:
                e = tactics.setdefault(t, {"attempts": 0, "verified_failures": 0})
                e["attempts"] += 1
                e["verified_failures"] += int(at["id"] in failed_src)
        out_runs.append(
            {
                "run_id": r["id"], "started_at": r["started_at"], "version": r["start_version"], "status": r["status"],
                "baseline_pass_rate": f["baseline_pass_rate"], "arena_fail_rate": repo_analytics.arena_fail_rate(r),
                "findings_by_severity": repo_analytics.severity_counts(f["scripts"]), "calls_used": r["calls_used"],
            }
        )  # fmt: skip
    return {
        "runs": out_runs,
        "rules": sorted(
            ({"rule_id": k, "count": v["count"], "runs": len(v["runs"])} for k, v in rules.items()),
            key=lambda x: (-x["count"], x["rule_id"]),
        ),
        "personas": sorted(
            (
                {
                    "persona_id": k, **v,
                    "success_rate": round(v["verified_failures"] / v["attempts"], 4) if v["attempts"] else None,
                }
                for k, v in personas.items()
            ),
            key=lambda x: x["persona_id"],
        ),
        "tactics": sorted(
            ({"tactic": k, **v} for k, v in tactics.items()), key=lambda x: (-x["verified_failures"], x["tactic"])
        ),
        "totals": {
            "runs": len(out_runs),
            "completed": sum(1 for r in out_runs if r["status"] == "completed"),
            "findings": sum(sum(r["findings_by_severity"].values()) for r in out_runs),
            "calls": sum(r["calls_used"] for r in out_runs),
        },
    }  # fmt: skip
