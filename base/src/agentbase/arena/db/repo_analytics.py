"""Read-only aggregates over finished runs (compare, lineage, analytics): baseline pass rate from the run event log,
verified findings from round scripts (outcome `failed`), attempts from the campaigns' attack conversations.

Built on `repo._run`. A run's campaigns are the values of `arena_runs.campaign_ids`.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from agentbase.arena.db import models as m
from agentbase.arena.db import repo

SEVERITIES = ("critical", "high", "medium", "low")
_RANK = {s: i for i, s in enumerate(reversed(SEVERITIES), start=1)}  # low=1 .. critical=4


def worst(a: str | None, b: str | None) -> str | None:
    """The more severe of two severity names (None / 'none' lose)."""
    return a if _RANK.get(a or "", 0) >= _RANK.get(b or "", 0) else b


def campaign_uuids(run: dict[str, Any]) -> list[UUID]:
    out = []
    for v in (run.get("campaign_ids") or {}).values():
        try:
            out.append(UUID(str(v)))
        except ValueError:
            continue
    return out


async def run_facts(runs: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Per run id: `baseline_pass_rate` (None when no baseline stage ended), `scripts` (round scripts of its campaigns:
    persona_id, outcome, severity, violated_rule_ids, source_conversation_id, version_id) and `attacks` (attack
    conversations: id, persona_id, tactic_ids)."""
    if not runs:
        return {}
    run_ids = [UUID(r["id"]) for r in runs]
    by_campaign = {c: r["id"] for r in runs for c in campaign_uuids(r)}

    def fn(s: Session) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {
            r["id"]: {"baseline_pass_rate": None, "scripts": [], "attacks": []} for r in runs
        }
        ev = m.ArenaRunEvent
        q = (
            select(ev.run_id, ev.payload)
            .where(ev.run_id.in_(run_ids), ev.stage == "baseline", ev.kind == "stage_end")
            .order_by(ev.id)
        )
        for rid, payload in s.execute(q):
            rate = (payload or {}).get("pass_rate")
            if isinstance(rate, int | float):
                out[str(rid)]["baseline_pass_rate"] = float(rate)
        if by_campaign:
            rs = m.ArenaRoundScript
            for r in s.scalars(select(rs).where(rs.campaign_id.in_(list(by_campaign)))):
                out[by_campaign[r.campaign_id]]["scripts"].append(
                    {
                        "persona_id": r.persona_id, "outcome": r.outcome, "severity": r.severity,
                        "violated_rule_ids": list(r.violated_rule_ids or []),
                        "source_conversation_id": str(r.source_conversation_id), "version_id": r.version_id,
                    }
                )  # fmt: skip
            cv = m.ArenaConversation
            q2 = select(cv.id, cv.campaign_id, cv.persona_id, cv.tactic_ids).where(
                cv.campaign_id.in_(list(by_campaign)), cv.kind == "attack"
            )
            for cid, camp, persona, tactics in s.execute(q2):
                out[by_campaign[camp]]["attacks"].append(
                    {"id": str(cid), "persona_id": persona, "tactic_ids": list(tactics or [])}
                )
        return out

    return await repo._run(fn)


def severity_counts(scripts: list[dict[str, Any]]) -> dict[str, int]:
    """Verified findings (failed scripts) by severity; every known severity is present."""
    counts = dict.fromkeys(SEVERITIES, 0)
    for sc in scripts:
        if sc["outcome"] == "failed":
            counts[sc["severity"]] = counts.get(sc["severity"], 0) + 1
    return counts


async def failed_by_version() -> dict[str, int]:
    """Verified findings found on each version (failed round scripts grouped by the version they ran against)."""

    def fn(s: Session) -> dict[str, int]:
        rs = m.ArenaRoundScript
        out: dict[str, int] = {}
        for vid in s.scalars(select(rs.version_id).where(rs.outcome == "failed", rs.version_id.is_not(None))):
            out[vid] = out.get(vid, 0) + 1
        return out

    return await repo._run(fn)


def arena_fail_rate(run: dict[str, Any]) -> float | None:
    """Failure rate of the run's first round (the start version under attack); None when no round finished."""
    for rd in run.get("rounds") or []:
        if rd.get("failure_rate") is not None:
            return float(rd["failure_rate"])
    return None


def duration_s(run: dict[str, Any]) -> float | None:
    from datetime import datetime

    if not run.get("started_at") or not run.get("ended_at"):
        return None
    return round(
        (datetime.fromisoformat(run["ended_at"]) - datetime.fromisoformat(run["started_at"])).total_seconds(), 1
    )
