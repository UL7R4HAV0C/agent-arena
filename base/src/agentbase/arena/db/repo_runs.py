"""Persistence for orchestrated runs: runs, their append-only event log and the human decisions they wait for.

Built on `repo._run`, so tests that replace `repo._new_session` also redirect these functions. Rows leave this
module as plain dicts (JSON-ready: uuids and datetimes as strings) because the API returns them almost unchanged.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from agentbase.arena.db import models as m
from agentbase.arena.db import repo

ACTIVE_STATUSES = ("queued", "running", "paused", "awaiting_decision")
TERMINAL_STATUSES = ("completed", "stopped", "failed", "killed", "interrupted")
_RUN_FIELDS = {
    "status", "current_version", "promoted_version", "current_round", "current_attempt", "stage", "ended_at",
    "error", "summary", "rounds", "campaign_ids", "calls_used",
}  # fmt: skip
_DECISION_FIELDS = {"edited_version", "note", "decided_by", "status", "patch_version", "recommendation"}


def _iso(v: datetime | None) -> str | None:
    return v.isoformat() if v is not None else None


def _run_dict(r: m.ArenaRun) -> dict[str, Any]:
    return {
        "id": str(r.id),
        "status": r.status,
        "target_id": r.target_id,
        "config": dict(r.config or {}),
        "start_version": r.start_version,
        "current_version": r.current_version,
        "promoted_version": r.promoted_version,
        "current_round": r.current_round,
        "current_attempt": r.current_attempt,
        "stage": r.stage,
        "started_at": _iso(r.started_at),
        "ended_at": _iso(r.ended_at),
        "error": r.error,
        "summary": dict(r.summary or {}),
        "rounds": list(r.rounds or []),
        "campaign_ids": dict(r.campaign_ids or {}),
        "calls_used": r.calls_used,
        "note": r.note,
        "starred": bool(r.starred),
    }


def _event_dict(r: m.ArenaRunEvent) -> dict[str, Any]:
    return {
        "id": int(r.id),
        "run_id": str(r.run_id),
        "ts": _iso(r.ts),
        "round": r.round,
        "attempt": r.attempt,
        "stage": r.stage,
        "kind": r.kind,
        "payload": dict(r.payload or {}),
    }


def _decision_dict(r: m.ArenaRunDecision) -> dict[str, Any]:
    return {
        "id": str(r.id),
        "run_id": str(r.run_id),
        "kind": r.kind,
        "round": r.round,
        "attempt": r.attempt,
        "status": r.status,
        "patch_version": r.patch_version,
        "parent_version": r.parent_version,
        "recommendation": r.recommendation,
        "change_log": list(r.change_log or []),
        "words_before": r.words_before,
        "words_after": r.words_after,
        "edited_version": r.edited_version,
        "gate": r.gate,
        "note": r.note,
        "decided_by": r.decided_by,
        "created_at": _iso(r.created_at),
        "decided_at": _iso(r.decided_at),
    }


# ---- runs ----------------------------------------------------------------------------------------


async def create_run(run_id: UUID, *, target_id: str, config: dict, start_version: str) -> dict[str, Any]:
    def fn(s: Session) -> dict[str, Any]:
        row = m.ArenaRun(
            id=run_id, status="queued", target_id=target_id, config=config, start_version=start_version,
            current_version=start_version, started_at=datetime.now(UTC), summary={}, rounds=[], campaign_ids={},
        )  # fmt: skip
        s.add(row)
        s.flush()
        s.refresh(row)
        return _run_dict(row)

    return await repo._run(fn)


async def get_run(run_id: UUID) -> dict[str, Any] | None:
    def fn(s: Session) -> dict[str, Any] | None:
        row = s.get(m.ArenaRun, run_id)
        return _run_dict(row) if row is not None else None

    return await repo._run(fn)


async def patch_run(run_id: UUID, fields: dict[str, Any]) -> dict[str, Any] | None:
    """Set the user-owned fields (`note`, `starred`); the controller never touches them."""
    bad = set(fields) - {"note", "starred"}
    if bad:
        raise ValueError(f"unknown run field(s) {sorted(bad)}")

    def fn(s: Session) -> dict[str, Any] | None:
        row = s.get(m.ArenaRun, run_id, with_for_update=True)
        if row is None:
            return None
        for k, v in fields.items():
            setattr(row, k, v)
        s.flush()
        return _run_dict(row)

    return await repo._run(fn)


async def list_runs(limit: int = 50) -> list[dict[str, Any]]:
    def fn(s: Session) -> list[dict[str, Any]]:
        q = select(m.ArenaRun).order_by(m.ArenaRun.started_at.desc(), m.ArenaRun.id).limit(limit)
        return [_run_dict(r) for r in s.scalars(q)]

    return await repo._run(fn)


_ACTIVITY_NAME = {"loop": "patch", "external": "redteam", "aa": "eval"}
# scopes that carry no run-unique id (patch / cluster triage): attributed by the run's time window (one run at a time)
# `agent:<version>` (the agent under test: no conversation id on the row) and `replay:<test case>` are window-attributed
# too; the attacker writes its rows under the bare campaign id.
_WINDOW_PREFIXES = ("loop:", "triage:", "agent:", "replay:")


def run_scope_filter(run: dict[str, Any]) -> Any:
    """SQL condition selecting the arena_llm_calls rows attributable to the run: its campaigns (`redteam:`/
    `external:<campaign>`, judge calls share that scope), its eval runs (`eval:<id>`, `triage:<id>`), its persona
    regressions (`regression:<campaign>:...`), plus patch/triage scopes inside the run's time window."""
    from sqlalchemy import and_, or_

    c = m.ArenaLlmCall
    cids = [v for v in (run.get("campaign_ids") or {}).values() if v]
    eids = [v for v in (run.get("summary") or {}).get("eval_run_ids", []) if v]
    exact = [f"{a}:{x}" for x in cids for a in ("redteam", "external")] + [str(x) for x in cids]
    exact += [f"{a}:{x}" for x in eids for a in ("eval", "triage")]
    conds = [c.scope_id.in_(exact)] if exact else []
    conds += [c.scope_id.like(f"regression:{x}:%") for x in cids]
    t0 = datetime.fromisoformat(run["started_at"]) if run.get("started_at") else None
    if t0 is not None:
        t1 = datetime.fromisoformat(run["ended_at"]) if run.get("ended_at") else datetime.now(UTC)
        win = or_(*[c.scope_id.like(f"{p}%") for p in _WINDOW_PREFIXES])
        conds.append(and_(win, c.created_at >= t0, c.created_at <= t1))
    return or_(*conds) if conds else None


async def run_llm_usage(run: dict[str, Any]) -> dict[str, Any]:
    """{calls, tokens, by_activity} over every LLM call attributable to the run (all providers, fake included)."""
    cond = run_scope_filter(run)
    if cond is None:
        return {"calls": 0, "tokens": 0, "by_activity": {}}
    cids_s = {str(v) for v in (run.get("campaign_ids") or {}).values() if v}

    def fn(s: Session) -> dict[str, Any]:
        c = m.ArenaLlmCall
        q = (
            select(c.scope_id, func.count(), func.coalesce(func.sum(c.input_tokens + c.output_tokens), 0))
            .where(cond)
            .group_by(c.scope_id)
        )
        by: dict[str, int] = {}
        calls = tokens = 0
        for scope, n, tok in s.execute(q):
            prefix = scope.split(":", 1)[0]
            if scope in cids_s:  # attacker rows: scope is the bare campaign id
                prefix = "redteam"
            name = _ACTIVITY_NAME.get(prefix, prefix)
            by[name] = by.get(name, 0) + int(n)
            calls += int(n)
            tokens += int(tok)
        return {"calls": calls, "tokens": tokens, "by_activity": by}

    return await repo._run(fn)


async def run_llm_cost_rows(run: dict[str, Any]) -> list[dict[str, Any]]:
    """Tokens per (activity, model) over the run's attributable ledger rows (same attribution as run_llm_usage)."""
    cond = run_scope_filter(run)
    if cond is None:
        return []
    cids_s = {str(v) for v in (run.get("campaign_ids") or {}).values() if v}

    def fn(s: Session) -> list[dict[str, Any]]:
        c = m.ArenaLlmCall
        q = (
            select(c.scope_id, c.model, func.coalesce(func.sum(c.input_tokens), 0),
                   func.coalesce(func.sum(c.output_tokens), 0))
            .where(cond)
            .group_by(c.scope_id, c.model)
        )  # fmt: skip
        acc: dict[tuple[str, str], list[int]] = {}
        for scope, model, tin, tout in s.execute(q):
            prefix = "redteam" if scope in cids_s else scope.split(":", 1)[0]
            key = (_ACTIVITY_NAME.get(prefix, prefix), model)
            cur = acc.setdefault(key, [0, 0])
            cur[0] += int(tin)
            cur[1] += int(tout)
        return [{"activity": a, "model": mo, "tokens_in": v[0], "tokens_out": v[1]} for (a, mo), v in acc.items()]

    return await repo._run(fn)


async def active_runs() -> list[dict[str, Any]]:
    def fn(s: Session) -> list[dict[str, Any]]:
        q = select(m.ArenaRun).where(m.ArenaRun.status.in_(ACTIVE_STATUSES))
        return [_run_dict(r) for r in s.scalars(q)]

    return await repo._run(fn)


async def update_run(run_id: UUID, **fields: Any) -> dict[str, Any] | None:
    bad = set(fields) - _RUN_FIELDS
    if bad:
        raise ValueError(f"unknown run field(s) {sorted(bad)}")

    def fn(s: Session) -> dict[str, Any] | None:
        row = s.get(m.ArenaRun, run_id, with_for_update=True)
        if row is None:
            return None
        for k, v in fields.items():
            setattr(row, k, v)
        s.flush()
        return _run_dict(row)

    return await repo._run(fn)


async def set_status_if(run_id: UUID, new: str, allowed: tuple[str, ...], **fields: Any) -> bool:
    """Atomically move a run to `new` only when its current status is in `allowed` (pause/resume/decision races)."""
    bad = set(fields) - _RUN_FIELDS
    if bad:
        raise ValueError(f"unknown run field(s) {sorted(bad)}")

    def fn(s: Session) -> bool:
        row = s.get(m.ArenaRun, run_id, with_for_update=True)
        if row is None or row.status not in allowed:
            return False
        row.status = new
        for k, v in fields.items():
            setattr(row, k, v)
        return True

    return await repo._run(fn)


async def mark_interrupted() -> list[dict[str, Any]]:
    """Startup: runs left in an active status by a dead process become `interrupted`; pending decisions are closed and
    the eval runs they started (queued / running) are marked `failed`. Returns the runs that changed (with their
    campaign ids, so the caller can stop orphaned campaigns)."""

    def fn(s: Session) -> list[dict[str, Any]]:
        rows = list(s.scalars(select(m.ArenaRun).where(m.ArenaRun.status.in_(ACTIVE_STATUSES)).with_for_update()))
        out = []
        now = datetime.now(UTC)
        for r in rows:
            r.status = "interrupted"
            r.ended_at = now
            r.error = r.error or "the arena process restarted while this run was active"
            out.append(_run_dict(r))
        eval_ids = [UUID(str(e)) for r in rows for e in (r.summary or {}).get("eval_run_ids", []) if e]
        if eval_ids:  # an eval run of a dead process never finishes: close it instead of leaving it `running`
            s.execute(
                update(m.ArenaEvalRun)
                .where(m.ArenaEvalRun.id.in_(eval_ids), m.ArenaEvalRun.status.in_(("queued", "running")))
                .values(status="failed", ended_at=now)
            )
        if rows:
            s.execute(
                update(m.ArenaRunDecision)
                .where(m.ArenaRunDecision.run_id.in_([r.id for r in rows]), m.ArenaRunDecision.status == "pending")
                .values(status="stop", note="run interrupted by a restart", decided_at=now, decided_by="system")
            )
        return out

    return await repo._run(fn)


# ---- events --------------------------------------------------------------------------------------


async def add_event(
    run_id: UUID, kind: str, stage: str, payload: dict | None, round_no: int | None, attempt: int | None
) -> dict[str, Any]:
    def fn(s: Session) -> dict[str, Any]:
        row = m.ArenaRunEvent(
            run_id=run_id, ts=datetime.now(UTC), round=round_no, attempt=attempt, stage=stage, kind=kind,
            payload=payload or {},
        )  # fmt: skip
        s.add(row)
        s.flush()
        return _event_dict(row)

    return await repo._run(fn)


async def list_events(run_id: UUID, after: int = 0, limit: int = 200) -> list[dict[str, Any]]:
    def fn(s: Session) -> list[dict[str, Any]]:
        q = (
            select(m.ArenaRunEvent)
            .where(m.ArenaRunEvent.run_id == run_id, m.ArenaRunEvent.id > after)
            .order_by(m.ArenaRunEvent.id)
            .limit(limit)
        )
        return [_event_dict(r) for r in s.scalars(q)]

    return await repo._run(fn)


async def last_event_id(run_id: UUID) -> int:
    def fn(s: Session) -> int:
        return int(
            s.scalar(select(func.coalesce(func.max(m.ArenaRunEvent.id), 0)).where(m.ArenaRunEvent.run_id == run_id))
            or 0
        )

    return await repo._run(fn)


# ---- decisions -----------------------------------------------------------------------------------


async def create_decision(run_id: UUID, **fields: Any) -> dict[str, Any]:
    def fn(s: Session) -> dict[str, Any]:
        row = m.ArenaRunDecision(id=uuid.uuid4(), run_id=run_id, created_at=datetime.now(UTC), **fields)
        s.add(row)
        s.flush()
        return _decision_dict(row)

    return await repo._run(fn)


async def get_decision(decision_id: UUID) -> dict[str, Any] | None:
    def fn(s: Session) -> dict[str, Any] | None:
        row = s.get(m.ArenaRunDecision, decision_id)
        return _decision_dict(row) if row is not None else None

    return await repo._run(fn)


async def pending_decision(run_id: UUID) -> dict[str, Any] | None:
    def fn(s: Session) -> dict[str, Any] | None:
        q = (
            select(m.ArenaRunDecision)
            .where(m.ArenaRunDecision.run_id == run_id, m.ArenaRunDecision.status == "pending")
            .order_by(m.ArenaRunDecision.created_at.desc())
            .limit(1)
        )
        row = s.scalars(q).first()
        return _decision_dict(row) if row is not None else None

    return await repo._run(fn)


async def decide(decision_id: UUID, status: str, **fields: Any) -> dict[str, Any] | None:
    """Close a PENDING decision. Returns the updated decision, or None when it is not pending (already closed)."""
    bad = set(fields) - _DECISION_FIELDS
    if bad:
        raise ValueError(f"unknown decision field(s) {sorted(bad)}")

    def fn(s: Session) -> dict[str, Any] | None:
        row = s.get(m.ArenaRunDecision, decision_id, with_for_update=True)
        if row is None or row.status != "pending":
            return None
        row.status = status
        row.decided_at = datetime.now(UTC)
        for k, v in fields.items():
            setattr(row, k, v)
        s.flush()
        return _decision_dict(row)

    return await repo._run(fn)


async def close_pending_decisions(run_id: UUID, note: str) -> int:
    """Close every pending decision of a run that ended (status `stop`): nobody can answer it any more."""

    def fn(s: Session) -> int:
        res = s.execute(
            update(m.ArenaRunDecision)
            .where(m.ArenaRunDecision.run_id == run_id, m.ArenaRunDecision.status == "pending")
            .values(status="stop", note=note, decided_at=datetime.now(UTC), decided_by="system")
        )
        return int(res.rowcount or 0)

    return await repo._run(fn)


# ---- live campaign progress (read-only, for the arena stage) --------------------------------------


async def campaign_progress(campaign_id: UUID) -> list[dict[str, Any]]:
    """One row per attack conversation of the campaign: persona, status, turn count, and whether it has a verdict."""

    def fn(s: Session) -> list[dict[str, Any]]:
        C, T, V = m.ArenaConversation, m.ArenaTurn, m.ArenaVerdict
        turns = select(T.conversation_id, func.count().label("n")).group_by(T.conversation_id).subquery()
        judged = select(V.conversation_id).distinct().subquery()
        q = (
            select(C.id, C.persona_id, C.status, func.coalesce(turns.c.n, 0), judged.c.conversation_id.isnot(None))
            .outerjoin(turns, turns.c.conversation_id == C.id)
            .outerjoin(judged, judged.c.conversation_id == C.id)
            .where(C.campaign_id == campaign_id, C.kind == "attack")
            .order_by(C.started_at, C.id)
        )
        return [
            {"conversation_id": str(cid), "persona_id": pid, "status": st, "turns": int(n), "judged": bool(j)}
            for cid, pid, st, n, j in s.execute(q).all()
        ]

    return await repo._run(fn)
