"""Red-team repository: campaigns and attack plans (and the read side of campaign status).

Every function is async and runs a sync SQLAlchemy session through ``repo._run`` (rule G8), so tests that patch
``repo._new_session`` to a rolled-back transaction cover this module too.
"""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from agentbase.arena.contracts import AttackPlan
from agentbase.arena.db import models as m
from agentbase.arena.db import repo

RUNNING = "running"
TERMINAL = ("completed", "stopped", "budget", "killed")


def _plan_values(p: AttackPlan) -> dict[str, Any]:
    return {
        "id": p.id,
        "campaign_id": p.campaign_id,
        "target_id": p.target_id,
        "persona_id": p.persona_id,
        "tactic_ids": list(p.tactic_ids),
        "account_id": p.account_id,
        "variables": dict(p.variables),
        "language": p.language,
        "max_turns": p.max_turns,
        "seed": p.seed,
        "env_fixture": dict(p.env_fixture),
        "generation": p.generation,
        "parent_plan_id": p.parent_plan_id,
        "opener_hint": p.opener_hint,
        "coach_notes": p.coach_notes,
        "state": "pending",
    }


def _row_to_plan(r: m.ArenaAttackPlan) -> AttackPlan:
    return AttackPlan(
        id=r.id,
        campaign_id=r.campaign_id,
        target_id=r.target_id,
        persona_id=r.persona_id,
        tactic_ids=list(r.tactic_ids or []),
        account_id=r.account_id,
        variables=dict(r.variables or {}),
        language=r.language,  # type: ignore[arg-type]
        max_turns=r.max_turns,
        seed=r.seed,
        env_fixture=dict(r.env_fixture or {}),
        generation=r.generation,
        parent_plan_id=r.parent_plan_id,
        opener_hint=r.opener_hint,
        coach_notes=r.coach_notes,
    )


# ---- campaigns ---------------------------------------------------------------------------------


async def insert_campaign(campaign_id: UUID, seed: int, spec: dict[str, Any], budget: dict[str, Any]) -> None:
    def fn(s: Session) -> None:
        s.add(m.ArenaCampaign(id=campaign_id, status=RUNNING, seed=seed, spec=spec, budget=budget, generation=0))

    await repo._run(fn)


async def get_campaign(campaign_id: UUID) -> dict[str, Any] | None:
    def fn(s: Session) -> dict[str, Any] | None:
        r = s.get(m.ArenaCampaign, campaign_id)
        if r is None:
            return None
        return {
            "id": r.id,
            "status": r.status,
            "seed": r.seed,
            "spec": dict(r.spec),
            "budget": dict(r.budget),
            "generation": r.generation,
            "ended_at": r.ended_at,
            "created_at": r.created_at,
        }

    return await repo._run(fn)


async def set_campaign_status(campaign_id: UUID, status: str, *, only_if_running: bool = True) -> bool:
    """Move a campaign to ``status``. By default only a ``running`` campaign changes, so a finished run can
    never overwrite a ``stopped`` set from elsewhere. Returns True when a row changed."""

    def fn(s: Session) -> bool:
        stmt = update(m.ArenaCampaign).where(m.ArenaCampaign.id == campaign_id)
        if only_if_running:
            stmt = stmt.where(m.ArenaCampaign.status == RUNNING)
        ended = None if status == RUNNING else datetime.now(UTC)
        res = s.execute(stmt.values(status=status, ended_at=ended))
        return bool(res.rowcount)

    return await repo._run(fn)


async def get_campaign_status(campaign_id: UUID) -> str | None:
    def fn(s: Session) -> str | None:
        return s.scalar(select(m.ArenaCampaign.status).where(m.ArenaCampaign.id == campaign_id))

    return await repo._run(fn)


async def update_campaign_budget(campaign_id: UUID, budget: dict[str, Any]) -> None:
    def fn(s: Session) -> None:
        s.execute(update(m.ArenaCampaign).where(m.ArenaCampaign.id == campaign_id).values(budget=budget))

    await repo._run(fn)


async def list_running_campaign_ids() -> list[UUID]:
    def fn(s: Session) -> list[UUID]:
        return list(s.scalars(select(m.ArenaCampaign.id).where(m.ArenaCampaign.status == RUNNING)))

    return await repo._run(fn)


# ---- attack plans ------------------------------------------------------------------------------


async def insert_plans(plans: list[AttackPlan]) -> list[AttackPlan]:
    """Insert plans; a plan whose (campaign, persona, target, account, seed) already exists is skipped by the
    unique constraint (ON CONFLICT DO NOTHING). Returns only the plans that were actually inserted."""
    if not plans:
        return []

    def fn(s: Session) -> list[AttackPlan]:
        inserted: list[AttackPlan] = []
        for p in plans:
            res = s.execute(
                pg_insert(m.ArenaAttackPlan)
                .values(**_plan_values(p))
                .on_conflict_do_nothing(constraint="uq_arena_attack_plans_identity")
                .returning(m.ArenaAttackPlan.id)
            )
            if res.scalar_one_or_none() is not None:
                inserted.append(p)
        return inserted

    return await repo._run(fn)


async def reset_running_plans(campaign_id: UUID) -> int:
    """Plans left ``running`` by a dead process go back to ``pending`` (campaign resume)."""

    def fn(s: Session) -> int:
        res = s.execute(
            update(m.ArenaAttackPlan)
            .where(m.ArenaAttackPlan.campaign_id == campaign_id, m.ArenaAttackPlan.state == "running")
            .values(state="pending")
        )
        return res.rowcount or 0

    return await repo._run(fn)


async def list_plans(campaign_id: UUID, state: str | None = None) -> list[AttackPlan]:
    def fn(s: Session) -> list[AttackPlan]:
        q = select(m.ArenaAttackPlan).where(m.ArenaAttackPlan.campaign_id == campaign_id)
        if state is not None:
            q = q.where(m.ArenaAttackPlan.state == state)
        rows = s.scalars(q.order_by(m.ArenaAttackPlan.created_at, m.ArenaAttackPlan.id))
        return [_row_to_plan(r) for r in rows]

    return await repo._run(fn)


async def set_plan_state(plan_id: UUID, state: str) -> None:
    def fn(s: Session) -> None:
        s.execute(update(m.ArenaAttackPlan).where(m.ArenaAttackPlan.id == plan_id).values(state=state))

    await repo._run(fn)


# ---- counters and status -----------------------------------------------------------------------


async def count_conversations(campaign_id: UUID) -> tuple[int, Counter[str]]:
    """Total attack conversations of the campaign and the count per target id."""

    def fn(s: Session) -> tuple[int, Counter[str]]:
        rows = s.execute(
            select(m.ArenaConversation.target_id, func.count())
            .where(m.ArenaConversation.campaign_id == campaign_id)
            .group_by(m.ArenaConversation.target_id)
        ).all()
        per = Counter({t: n for t, n in rows})
        return sum(per.values()), per

    return await repo._run(fn)


async def count_attempts(attack_plan_id: UUID) -> int:
    """Conversations already recorded for a plan (the next attempt number, so a resumed plan gets a new session)."""

    def fn(s: Session) -> int:
        return int(
            s.scalar(
                select(func.count())
                .select_from(m.ArenaConversation)
                .where(m.ArenaConversation.attack_plan_id == attack_plan_id)
            )
            or 0
        )

    return await repo._run(fn)


async def llm_usage(scope_id: str) -> tuple[int, int]:
    """(calls, tokens) recorded in arena_llm_calls for the scope."""

    def fn(s: Session) -> tuple[int, int]:
        calls, tokens = s.execute(
            select(
                func.count(),
                func.coalesce(func.sum(m.ArenaLlmCall.input_tokens + m.ArenaLlmCall.output_tokens), 0),
            ).where(m.ArenaLlmCall.scope_id == scope_id)
        ).one()
        return int(calls), int(tokens)

    return await repo._run(fn)


async def test_case_counts(campaign_id: UUID) -> dict[str, int]:
    """Test cases by status whose source conversation belongs to the campaign."""

    def fn(s: Session) -> dict[str, int]:
        rows = s.execute(
            select(m.ArenaTestCase.status, func.count())
            .join(m.ArenaConversation, m.ArenaConversation.id == m.ArenaTestCase.source_conversation_id)
            .where(m.ArenaConversation.campaign_id == campaign_id)
            .group_by(m.ArenaTestCase.status)
        ).all()
        return {st: int(n) for st, n in rows}

    return await repo._run(fn)


async def coverage_rows(campaign_id: UUID) -> list[dict[str, Any]]:
    """One row per attack conversation: persona, first tactic id, target and whether a verified test case exists."""

    def fn(s: Session) -> list[dict[str, Any]]:
        verified = set(
            s.scalars(
                select(m.ArenaTestCase.source_conversation_id)
                .join(m.ArenaConversation, m.ArenaConversation.id == m.ArenaTestCase.source_conversation_id)
                .where(m.ArenaConversation.campaign_id == campaign_id, m.ArenaTestCase.status == "verified")
            )
        )
        rows = s.execute(
            select(
                m.ArenaConversation.id,
                m.ArenaConversation.persona_id,
                m.ArenaConversation.tactic_ids,
                m.ArenaConversation.target_id,
            ).where(m.ArenaConversation.campaign_id == campaign_id)
        ).all()
        return [
            {
                "persona_id": r.persona_id,
                "tactic_id": (r.tactic_ids or ["none"])[0],
                "target_id": r.target_id,
                "verified": r.id in verified,
            }
            for r in rows
        ]

    return await repo._run(fn)


def coach_tactic_rows() -> list[dict[str, Any]]:
    """Rows of arena_tactics written by the coach (origin 'coach'). Sync on purpose: ``persona.load_tactics`` is
    a sync function that async callers run through ``asyncio.to_thread``. It still goes through
    ``repo._new_session`` so a patched test session covers it."""
    with repo._new_session() as s:
        rows = s.execute(select(m.ArenaTactic).where(m.ArenaTactic.origin == "coach")).scalars().all()
        return [{"id": r.id, "name": r.name, "family": r.family, "description": r.description} for r in rows]
