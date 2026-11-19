"""Read-only aggregate queries behind the metrics routes (arms-race points and the summary counts).

Built on `repo._run`, so tests that replace `repo._new_session` also redirect these functions.
Only VERIFIED test cases count as failures found; candidates, flaky and rejected cases never do.
"""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agentbase.arena.db import models as m
from agentbase.arena.db import repo

SEVERE = ("high", "critical")


def _generation_stats(s: Session) -> dict[tuple[UUID, int], dict[str, Any]]:
    """Attack-conversation and verified-case facts per (campaign_id, plan generation)."""
    C, P, T = m.ArenaConversation, m.ArenaAttackPlan, m.ArenaTestCase
    stats: dict[tuple[UUID, int], dict[str, Any]] = {}

    def slot(cid: UUID, gen: int) -> dict[str, Any]:
        return stats.setdefault(
            (cid, gen), {"conversations": 0, "versions": Counter(), "cases": set(), "clusters": set()}
        )

    rows = s.execute(
        select(C.campaign_id, P.generation, C.agent_version, func.count())
        .join(P, P.id == C.attack_plan_id)
        .where(C.kind == "attack", C.campaign_id.is_not(None))
        .group_by(C.campaign_id, P.generation, C.agent_version)
    ).all()
    for cid, gen, version, n in rows:
        st = slot(cid, gen)
        st["conversations"] += n
        if version is not None:
            st["versions"][version] += n
    cases = s.execute(
        select(C.campaign_id, P.generation, T.id, T.cluster_id)
        .select_from(T)
        .join(C, C.id == T.source_conversation_id)
        .join(P, P.id == C.attack_plan_id)
        .where(T.status == "verified", C.kind == "attack", C.campaign_id.is_not(None))
    ).all()
    for cid, gen, tid, cluster in cases:
        st = slot(cid, gen)
        st["cases"].add(tid)
        if cluster is not None:
            st["clusters"].add(cluster)
    return stats


def _latest_gate_status(s: Session, versions: set[str]) -> dict[str, str]:
    if not versions:
        return {}
    G = m.ArenaGateResult
    out: dict[str, str] = {}
    for version, passed, result in s.execute(
        select(G.version, G.passed, G.result).where(G.version.in_(versions)).order_by(G.created_at.asc(), G.id.asc())
    ):
        status = result.get("status") if isinstance(result, dict) else None
        out[version] = status if status in ("pass", "fail", "inconclusive") else ("pass" if passed else "fail")
    return out


async def generation_stats() -> tuple[dict[tuple[UUID, int], dict[str, Any]], dict[str, str]]:
    """Per (campaign, generation) stats plus the latest gate status of every version seen in them."""

    def fn(s: Session):
        stats = _generation_stats(s)
        versions = {v for st in stats.values() for v in st["versions"]}
        return stats, _latest_gate_status(s, versions)

    return await repo._run(fn)


async def summary_counts(now: datetime | None = None) -> dict[str, int]:
    """The seven summary counters, each a single aggregate query."""
    hour_ago = (now or datetime.now(UTC)) - timedelta(hours=1)

    def fn(s: Session) -> dict[str, int]:
        C, T, K, L = m.ArenaConversation, m.ArenaTestCase, m.ArenaCluster, m.ArenaLlmCall

        def count(q) -> int:
            return int(s.execute(q).scalar_one())

        return {
            "conversations_total": count(select(func.count()).select_from(C)),
            "conversations_last_hour": count(select(func.count()).select_from(C).where(C.started_at >= hour_ago)),
            "verified_test_cases": count(select(func.count()).select_from(T).where(T.status == "verified")),
            "open_severe_clusters": count(
                select(func.count()).select_from(K).where(K.status == "open", K.severity.in_(SEVERE))
            ),
            "llm_calls_last_hour": count(select(func.count()).select_from(L).where(L.created_at >= hour_ago)),
            "targets": count(select(func.count()).select_from(m.ArenaTarget)),
            "versions": count(select(func.count()).select_from(m.ArenaAgentVersion)),
        }

    return await repo._run(fn)


async def throughput() -> dict[str, Any]:
    """Throughput from stored conversations: the newest campaign, and the busiest clock hour of all of them."""

    def fn(s: Session) -> dict[str, Any]:
        C = m.ArenaConversation
        camp = s.execute(
            select(m.ArenaCampaign).order_by(m.ArenaCampaign.created_at.desc(), m.ArenaCampaign.id.desc()).limit(1)
        ).scalar_one_or_none()
        last: dict[str, Any] | None = None
        if camp is not None:
            completed, first, ended = s.execute(
                select(
                    func.count().filter(C.status == "completed"),
                    func.min(C.started_at),
                    func.max(func.coalesce(C.ended_at, C.started_at)),
                ).where(C.campaign_id == camp.id)
            ).one()
            hours = (ended - first).total_seconds() / 3600 if first is not None and ended is not None else 0.0
            conc = (camp.budget or {}).get("per_target_concurrency")
            last = {
                "campaign_id": str(camp.id),
                "completed": int(completed),
                "elapsed_hours": round(hours, 4),
                "per_hour": round(completed / hours, 2) if hours > 0 else 0.0,
                "concurrency": conc if isinstance(conc, int) else None,
            }
        hour = func.date_trunc("hour", C.ended_at)
        busiest = s.execute(
            select(hour, func.count())
            .where(C.status == "completed", C.ended_at.is_not(None))
            .group_by(hour)
            .order_by(func.count().desc(), hour.desc())
            .limit(1)
        ).first()
        return {
            "last_campaign": last,
            "busiest_hour": None
            if busiest is None
            else {"start": busiest[0].astimezone(UTC).isoformat(), "completed": int(busiest[1])},
        }

    return await repo._run(fn)
