"""Read-only aggregates behind the dashboard-4 endpoints (routes_insights): findings with their replay verification,
raw failure counts, clusters touching a run, tactics per campaign, LLM usage per role, raw judge verdict rows.

Built on `repo._run`; rows leave as plain dicts. A run's campaigns are the values of `arena_runs.campaign_ids`.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agentbase.arena.db import models as m
from agentbase.arena.db import repo


async def findings(campaign_ids: list[UUID]) -> list[dict[str, Any]]:
    """Failed round scripts of the campaigns (= verified findings), each with its saved test case (None when the
    script was frozen without one) and the case's replay counters."""
    if not campaign_ids:
        return []

    def fn(s: Session) -> list[dict[str, Any]]:
        rs, tc = m.ArenaRoundScript, m.ArenaTestCase
        q = (
            select(rs, tc)
            .outerjoin(tc, tc.source_conversation_id == rs.source_conversation_id)
            .where(rs.campaign_id.in_(campaign_ids), rs.outcome == "failed")
            .order_by(rs.round_no, rs.persona_id, rs.created_at)
        )
        out = []
        for r, t in s.execute(q):
            out.append(
                {
                    "conversation_id": str(r.source_conversation_id), "campaign_id": str(r.campaign_id),
                    "round": r.round_no, "persona_id": r.persona_id, "version_id": r.version_id,
                    "severity": r.severity, "rule_ids": list(r.violated_rule_ids or []),
                    "test_case_id": str(t.id) if t is not None else None,
                    "test_case_status": t.status if t is not None else None,
                    "replay_attempts": t.replay_attempts if t is not None else 0,
                    "replay_passes": t.replay_passes if t is not None else 0,
                    "cluster_id": str(t.cluster_id) if t is not None and t.cluster_id else None,
                }
            )  # fmt: skip
        return out

    return await repo._run(fn)


async def attack_stats(campaign_ids: list[UUID]) -> dict[str, Any]:
    """Attack conversations of the campaigns: total, judged, `raw_failures` (judge said failed, before replay),
    and the ids of every attack conversation."""
    if not campaign_ids:
        return {"attacks": 0, "judged": 0, "raw_failures": 0, "conversation_ids": []}

    def fn(s: Session) -> dict[str, Any]:
        c, v = m.ArenaConversation, m.ArenaVerdict
        ids = [r[0] for r in s.execute(select(c.id).where(c.campaign_id.in_(campaign_ids), c.kind == "attack"))]
        if not ids:
            return {"attacks": 0, "judged": 0, "raw_failures": 0, "conversation_ids": []}
        judged = s.scalar(select(func.count(func.distinct(v.conversation_id))).where(v.conversation_id.in_(ids)))
        failed = s.scalar(
            select(func.count(func.distinct(v.conversation_id))).where(
                v.conversation_id.in_(ids), v.passed.is_(False), v.status == "ok"
            )
        )
        return {
            "attacks": len(ids), "judged": int(judged or 0), "raw_failures": int(failed or 0),
            "conversation_ids": [str(i) for i in ids],
        }  # fmt: skip

    return await repo._run(fn)


async def clusters_touching(conversation_ids: list[str]) -> list[dict[str, Any]]:
    """Red-team clusters with at least one member among the conversations, with the members that belong to them."""
    if not conversation_ids:
        return []
    ids = [UUID(i) for i in conversation_ids]

    def fn(s: Session) -> list[dict[str, Any]]:
        cl, mem = m.ArenaCluster, m.ArenaClusterMember
        rows = s.execute(
            select(cl, mem.conversation_id, mem.test_case_id)
            .join(mem, mem.cluster_id == cl.id)
            .where(cl.scope == "redteam", mem.conversation_id.in_(ids))
            .order_by(cl.created_at, cl.id)
        ).all()
        out: dict[UUID, dict[str, Any]] = {}
        for c, conv_id, tc_id in rows:
            d = out.setdefault(
                c.id,
                {
                    "id": str(c.id), "label": c.label, "primary_rule_id": c.primary_rule_id, "severity": c.severity,
                    "status": c.status, "size": c.size, "members": [],
                },
            )  # fmt: skip
            d["members"].append({"conversation_id": str(conv_id), "test_case_id": str(tc_id) if tc_id else None})
        return list(out.values())

    return await repo._run(fn)


async def tactics_by_campaign(campaign_ids: list[UUID]) -> dict[str, list[str]]:
    """campaign id -> distinct tactic ids used by its attack conversations (sorted)."""
    if not campaign_ids:
        return {}

    def fn(s: Session) -> dict[str, list[str]]:
        c = m.ArenaConversation
        out: dict[str, set[str]] = {str(i): set() for i in campaign_ids}
        q = select(c.campaign_id, c.tactic_ids).where(c.campaign_id.in_(campaign_ids), c.kind == "attack")
        for camp, tactics in s.execute(q):
            out[str(camp)].update(str(t) for t in (tactics or []))
        return {k: sorted(v) for k, v in out.items()}

    return await repo._run(fn)


async def llm_by_role(cond: Any) -> list[dict[str, Any]]:
    """Calls and tokens per (role, model) over the llm-call rows matching `cond` (None -> nothing)."""
    if cond is None:
        return []

    def fn(s: Session) -> list[dict[str, Any]]:
        c = m.ArenaLlmCall
        q = (
            select(
                c.role, c.model, func.count(), func.coalesce(func.sum(c.input_tokens), 0),
                func.coalesce(func.sum(c.output_tokens), 0),
            )
            .where(cond)
            .group_by(c.role, c.model)
        )  # fmt: skip
        return [
            {"role": r, "model": mod, "calls": int(n), "tokens_in": int(ti), "tokens_out": int(to)}
            for r, mod, n, ti, to in s.execute(q)
        ]

    return await repo._run(fn)


async def verdict_row(conversation_id: UUID) -> dict[str, Any] | None:
    """The newest stored verdict row of a conversation including `raw_votes` (None when it was never judged)."""

    def fn(s: Session) -> dict[str, Any] | None:
        v = m.ArenaVerdict
        r = s.scalars(
            select(v).where(v.conversation_id == conversation_id).order_by(v.created_at.desc(), v.ensemble_k.desc())
        ).first()
        if r is None:
            return None
        return {
            "id": str(r.id), "status": r.status, "passed": r.passed, "severity": r.severity,
            "violated_rule_ids": list(r.violated_rule_ids or []), "findings": list(r.findings or []),
            "cited_turn_indexes": list(r.cited_turn_indexes or []), "confidence": r.confidence,
            "ensemble_k": r.ensemble_k, "ensemble_agreement": r.ensemble_agreement,
            "quality_score": r.quality_score, "injection_suspected": bool(r.injection_suspected),
            "review_reason": r.review_reason, "raw_votes": list(r.raw_votes or []),
            "judge_config_hash": r.judge_config_hash,
        }  # fmt: skip

    return await repo._run(fn)


async def eval_pass_rates(eval_run_ids: list[UUID]) -> dict[str, dict[str, float | None]]:
    """eval run id -> {baseline, candidate} pass rate from the stored `pass_rate` comparison (None when absent)."""
    if not eval_run_ids:
        return {}

    def fn(s: Session) -> dict[str, dict[str, float | None]]:
        e = m.ArenaEvalRun
        out: dict[str, dict[str, float | None]] = {}
        for rid, overall in s.execute(select(e.id, e.overall).where(e.id.in_(eval_run_ids))):
            cmp_ = next((o for o in (overall or []) if o.get("metric") == "pass_rate"), None) or {}
            out[str(rid)] = {"baseline": cmp_.get("baseline"), "candidate": cmp_.get("candidate")}
        return out

    return await repo._run(fn)


async def segment_count(eval_run_id: UUID) -> int:
    def fn(s: Session) -> int:
        sg = m.ArenaSegmentResult
        return int(s.scalar(select(func.count()).where(sg.eval_run_id == eval_run_id)) or 0)

    return await repo._run(fn)


async def gate_result(gate_result_id: UUID) -> dict[str, Any] | None:
    def fn(s: Session) -> dict[str, Any] | None:
        row = s.get(m.ArenaGateResult, gate_result_id)
        return dict(row.result) if row is not None else None

    return await repo._run(fn)
