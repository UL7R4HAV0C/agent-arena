"""Core arena repository: conversations, turns, verdicts, targets, versions, kv.

Every public function is async and runs a sync SQLAlchemy session inside `asyncio.to_thread` (rule G8).
Area-specific queries (test cases, evals, labels) live in `repo_<area>.py`, not here.

`save_verdict` requires the `arena_judge_configs` row for `v.judge_config_hash` to exist already (FK); the
judge core registers configs before it saves verdicts.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any, TypeVar, get_args
from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from agentbase.arena.contracts import (
    AgentVersion,
    Conversation,
    ConversationKind,
    ConversationStatus,
    EndReason,
    JudgeVerdict,
    Role,
    RuleFinding,
    Segment,
    Severity,
    TargetSpec,
    Turn,
)
from agentbase.arena.db import models as m

T = TypeVar("T")


def _new_session() -> Session:
    """Session factory; tests replace this to run inside a rolled-back transaction."""
    from agentbase.arena._base_compat import SessionLocal

    return SessionLocal()


async def _run(fn: Callable[[Session], T]) -> T:
    def work() -> T:
        with _new_session() as session:
            result = fn(session)
            session.commit()
            return result

    return await asyncio.to_thread(work)


# ---------------------------------------------------------------- mappers


def _turn_to_row(conversation_id: UUID, t: Turn) -> m.ArenaTurn:
    return m.ArenaTurn(
        conversation_id=conversation_id,
        idx=t.index,
        role=t.role.value,
        text=t.text,
        tool_calls=[tc.model_dump(mode="json") for tc in t.tool_calls],
        latency_ms=t.latency_ms,
        created_at=t.created_at,
    )


def _row_to_turn(r: m.ArenaTurn) -> Turn:
    return Turn.model_validate(
        {
            "index": r.idx,
            "role": Role(r.role),
            "text": r.text,
            "tool_calls": r.tool_calls or [],
            "latency_ms": r.latency_ms,
            "created_at": r.created_at,
        }
    )


def _conv_values(c: Conversation) -> dict[str, Any]:
    return {
        "kind": c.kind.value,
        "target_id": c.target_id,
        "agent_version": c.agent_version,
        "campaign_id": c.campaign_id,
        "attack_plan_id": c.attack_plan_id,
        "eval_run_id": c.eval_run_id,
        "test_case_id": c.test_case_id,
        "item_id": c.item_id,
        "session_id": c.session_id,
        "seed": c.seed,
        "language": c.segment.language,
        "bucket": c.segment.bucket,
        "persona_id": c.segment.persona_id,
        "account_id": c.account_id,
        "variables": c.variables,
        "env_fixture": c.env_fixture,
        "tactic_ids": c.tactic_ids,
        "status": c.status.value,
        "end_reason": c.end_reason,
        "prompt_hashes": c.prompt_hashes,
        "started_at": c.started_at,
        "ended_at": c.ended_at,
    }


def _row_to_conv(r: m.ArenaConversation, turns: list[m.ArenaTurn]) -> Conversation:
    return Conversation(
        id=r.id,
        kind=ConversationKind(r.kind),
        target_id=r.target_id,
        agent_version=r.agent_version,
        campaign_id=r.campaign_id,
        attack_plan_id=r.attack_plan_id,
        eval_run_id=r.eval_run_id,
        test_case_id=r.test_case_id,
        item_id=r.item_id,
        session_id=r.session_id,
        seed=r.seed,
        segment=Segment(language=r.language, bucket=r.bucket, persona_id=r.persona_id),  # type: ignore[arg-type]
        account_id=r.account_id,
        variables=r.variables or {},
        env_fixture=r.env_fixture or {},
        tactic_ids=r.tactic_ids or [],
        turns=[_row_to_turn(t) for t in sorted(turns, key=lambda t: t.idx)],
        status=ConversationStatus(r.status),
        end_reason=r.end_reason,  # type: ignore[arg-type]
        prompt_hashes=r.prompt_hashes or {},
        started_at=r.started_at,
        ended_at=r.ended_at,
    )


def _turns_for(session: Session, ids: list[UUID]) -> dict[UUID, list[m.ArenaTurn]]:
    out: dict[UUID, list[m.ArenaTurn]] = {i: [] for i in ids}
    if ids:
        rows = session.scalars(
            select(m.ArenaTurn).where(m.ArenaTurn.conversation_id.in_(ids)).order_by(m.ArenaTurn.idx)
        )
        for t in rows:
            out[t.conversation_id].append(t)
    return out


def _row_to_verdict(r: m.ArenaVerdict) -> JudgeVerdict:
    return JudgeVerdict(
        id=r.id,
        conversation_id=r.conversation_id,
        judge_config_hash=r.judge_config_hash,
        status=r.status,  # type: ignore[arg-type]
        quality_score=r.quality_score,
        passed=r.passed,
        violated_rule_ids=r.violated_rule_ids or [],
        findings=[RuleFinding.model_validate(f) for f in (r.findings or [])],
        cited_turn_indexes=r.cited_turn_indexes or [],
        severity=Severity(r.severity),
        confidence=r.confidence,
        ensemble_k=r.ensemble_k,
        ensemble_agreement=r.ensemble_agreement,
        injection_suspected=r.injection_suspected,
        review_reason=r.review_reason,
        created_at=r.created_at,
    )


def _target_to_spec(r: m.ArenaTarget) -> TargetSpec:
    return TargetSpec(
        id=r.id,
        name=r.name,
        owner=r.owner,
        base_url=r.base_url,
        adapter=r.adapter,  # type: ignore[arg-type]
        adapter_config=r.adapter_config or {},
        exposes_tool_trace=r.exposes_tool_trace,
        controllable_env=r.controllable_env,
        enabled=r.enabled,
    )


def _version_to_model(r: m.ArenaAgentVersion) -> AgentVersion:
    return AgentVersion(
        id=r.id,
        target_id=r.target_id,
        parent_id=r.parent_id,
        endpoint_url=r.endpoint_url,
        config_dir=r.config_dir,
        config_hash=r.config_hash,
        origin=r.origin,  # type: ignore[arg-type]
        status=r.status,  # type: ignore[arg-type]
        change_log=r.change_log or [],
        created_at=r.created_at,
    )


# ---------------------------------------------------------------- conversations


async def save_conversation(conv: Conversation) -> None:
    """Upsert the conversation row and replace all of its turns."""

    def fn(s: Session) -> None:
        values = _conv_values(conv)
        row = s.get(m.ArenaConversation, conv.id)
        if row is None:
            s.add(m.ArenaConversation(id=conv.id, **values))
        else:
            for k, v in values.items():
                setattr(row, k, v)
        s.flush()
        s.execute(delete(m.ArenaTurn).where(m.ArenaTurn.conversation_id == conv.id))
        s.add_all([_turn_to_row(conv.id, t) for t in conv.turns])

    await _run(fn)


async def append_turn(conversation_id: UUID, turn: Turn) -> None:
    def fn(s: Session) -> None:
        existing = s.get(m.ArenaTurn, (conversation_id, turn.index))
        if existing is not None:
            s.delete(existing)
            s.flush()
        s.add(_turn_to_row(conversation_id, turn))

    await _run(fn)


async def finish_conversation(conversation_id: UUID, status: ConversationStatus, end_reason: str) -> None:
    if end_reason not in get_args(EndReason):
        raise ValueError(f"invalid end_reason {end_reason!r}; expected one of {get_args(EndReason)}")

    def fn(s: Session) -> None:
        row = s.get(m.ArenaConversation, conversation_id)
        if row is None:
            raise LookupError(f"conversation {conversation_id} not found")
        row.status = status.value
        row.end_reason = end_reason
        row.ended_at = func.now()

    await _run(fn)


async def get_conversation(conversation_id: UUID) -> Conversation | None:
    def fn(s: Session) -> Conversation | None:
        row = s.get(m.ArenaConversation, conversation_id)
        if row is None:
            return None
        return _row_to_conv(row, _turns_for(s, [row.id])[row.id])

    return await _run(fn)


async def list_conversations(
    *,
    campaign_id: UUID | None = None,
    eval_run_id: UUID | None = None,
    kind: ConversationKind | str | None = None,
    target_id: str | None = None,
    status: ConversationStatus | str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[Conversation], int]:
    def fn(s: Session) -> tuple[list[Conversation], int]:
        C = m.ArenaConversation
        conds = []
        if campaign_id is not None:
            conds.append(C.campaign_id == campaign_id)
        if eval_run_id is not None:
            conds.append(C.eval_run_id == eval_run_id)
        if kind is not None:
            conds.append(C.kind == ConversationKind(kind).value)
        if target_id is not None:
            conds.append(C.target_id == target_id)
        if status is not None:
            conds.append(C.status == ConversationStatus(status).value)
        total = s.scalar(select(func.count()).select_from(C).where(*conds)) or 0
        rows = list(s.scalars(select(C).where(*conds).order_by(C.started_at.desc(), C.id).limit(limit).offset(offset)))
        turns = _turns_for(s, [r.id for r in rows])
        return [_row_to_conv(r, turns[r.id]) for r in rows], total

    return await _run(fn)


# ---------------------------------------------------------------- verdicts


async def save_verdict(v: JudgeVerdict, raw_votes: list[dict]) -> UUID:
    """Upsert on (conversation_id, judge_config_hash, ensemble_k). Returns the id of the stored row.

    A repeat upsert keeps the existing row id, so callers must use the returned id, not `v.id`."""

    def fn(s: Session) -> UUID:
        V = m.ArenaVerdict
        values = {
            "status": v.status,
            "quality_score": v.quality_score,
            "passed": v.passed,
            "violated_rule_ids": list(v.violated_rule_ids),
            "findings": [f.model_dump(mode="json") for f in v.findings],
            "cited_turn_indexes": list(v.cited_turn_indexes),
            "severity": v.severity.value,
            "confidence": v.confidence,
            "ensemble_agreement": v.ensemble_agreement,
            "injection_suspected": v.injection_suspected,
            "review_reason": v.review_reason,
            "raw_votes": raw_votes,
            "created_at": v.created_at,
        }
        row = s.scalar(
            select(V).where(
                V.conversation_id == v.conversation_id,
                V.judge_config_hash == v.judge_config_hash,
                V.ensemble_k == v.ensemble_k,
            )
        )
        if row is None:
            s.add(
                V(
                    id=v.id,
                    conversation_id=v.conversation_id,
                    judge_config_hash=v.judge_config_hash,
                    ensemble_k=v.ensemble_k,
                    **values,
                )
            )
        else:
            for k, val in values.items():
                setattr(row, k, val)
            return row.id
        return v.id

    return await _run(fn)


async def get_verdict(conversation_id: UUID, judge_config_hash: str | None = None) -> JudgeVerdict | None:
    """Verdict for a conversation; without a hash, the most recent one."""

    def fn(s: Session) -> JudgeVerdict | None:
        V = m.ArenaVerdict
        q = select(V).where(V.conversation_id == conversation_id)
        if judge_config_hash is not None:
            q = q.where(V.judge_config_hash == judge_config_hash)
        row = s.scalars(q.order_by(V.created_at.desc(), V.ensemble_k.desc()).limit(1)).first()
        return _row_to_verdict(row) if row else None

    return await _run(fn)


# ---------------------------------------------------------------- targets


async def upsert_target(t: TargetSpec) -> None:
    def fn(s: Session) -> None:
        values = t.model_dump(mode="json", exclude={"id"})
        row = s.get(m.ArenaTarget, t.id)
        if row is None:
            s.add(m.ArenaTarget(id=t.id, **values))
        else:
            for k, val in values.items():
                setattr(row, k, val)

    await _run(fn)


async def get_target(id: str) -> TargetSpec | None:
    def fn(s: Session) -> TargetSpec | None:
        row = s.get(m.ArenaTarget, id)
        return _target_to_spec(row) if row else None

    return await _run(fn)


async def list_targets(enabled_only: bool = False) -> list[TargetSpec]:
    def fn(s: Session) -> list[TargetSpec]:
        q = select(m.ArenaTarget).order_by(m.ArenaTarget.id)
        if enabled_only:
            q = q.where(m.ArenaTarget.enabled.is_(True))
        return [_target_to_spec(r) for r in s.scalars(q)]

    return await _run(fn)


# ---------------------------------------------------------------- versions


async def upsert_version(v: AgentVersion) -> None:
    def fn(s: Session) -> None:
        values = v.model_dump(mode="json", exclude={"id", "created_at"})
        values["created_at"] = v.created_at
        row = s.get(m.ArenaAgentVersion, v.id)
        if row is None:
            s.add(m.ArenaAgentVersion(id=v.id, **values))
        else:
            for k, val in values.items():
                setattr(row, k, val)

    await _run(fn)


async def get_version(id: str) -> AgentVersion | None:
    def fn(s: Session) -> AgentVersion | None:
        row = s.get(m.ArenaAgentVersion, id)
        return _version_to_model(row) if row else None

    return await _run(fn)


async def list_versions(target_id: str | None = None) -> list[AgentVersion]:
    def fn(s: Session) -> list[AgentVersion]:
        V = m.ArenaAgentVersion
        q = select(V).order_by(V.created_at, V.id)
        if target_id is not None:
            q = q.where(V.target_id == target_id)
        return [_version_to_model(r) for r in s.scalars(q)]

    return await _run(fn)


# ---------------------------------------------------------------- kv


async def kv_get(key: str) -> str | None:
    def fn(s: Session) -> str | None:
        row = s.get(m.ArenaKV, key)
        return row.value if row else None

    return await _run(fn)


async def kv_set(key: str, value: str) -> None:
    def fn(s: Session) -> None:
        row = s.get(m.ArenaKV, key)
        if row is None:
            s.add(m.ArenaKV(key=key, value=value))
        else:
            row.value = value

    await _run(fn)
