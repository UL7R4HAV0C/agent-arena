"""Round scripts (frozen transcripts of one round) and their regression results per candidate version.

Built on `repo._run`, so tests that replace `repo._new_session` also redirect these functions.
"""

from __future__ import annotations

import uuid
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from agentbase.arena.db import models as m
from agentbase.arena.db import repo

_SCRIPT_OUTCOMES = ("failed", "passed", "review")
_REGRESSION_OUTCOMES = ("passed", "failed", "review")
_KINDS = ("fix_check", "guard_check")
_SCRIPT_REQUIRED = (
    "campaign_id", "persona_id", "target_id", "source_conversation_id", "script", "script_hash", "outcome",
)
_REG_REQUIRED = ("script_id", "version_id", "kind", "outcome")


def _check(row: dict[str, Any], required: tuple[str, ...], what: str) -> None:
    missing = [k for k in required if row.get(k) is None]
    if missing:
        raise ValueError(f"{what} row is missing field(s) {missing}: {row!r:.200}")


def _script_dict(r: m.ArenaRoundScript) -> dict[str, Any]:
    return {
        "id": r.id,
        "campaign_id": r.campaign_id,
        "round_no": r.round_no,
        "persona_id": r.persona_id,
        "target_id": r.target_id,
        "version_id": r.version_id,
        "source_conversation_id": r.source_conversation_id,
        "script": r.script,
        "script_hash": r.script_hash,
        "outcome": r.outcome,
        "severity": r.severity,
        "violated_rule_ids": list(r.violated_rule_ids or []),
        "created_at": r.created_at,
    }


def _reg_dict(r: m.ArenaRoundRegression) -> dict[str, Any]:
    return {
        "id": r.id,
        "script_id": r.script_id,
        "version_id": r.version_id,
        "conversation_id": r.conversation_id,
        "kind": r.kind,
        "outcome": r.outcome,
        "severity": r.severity,
        "violated_rule_ids": list(r.violated_rule_ids or []),
        "created_at": r.created_at,
    }


async def save_round_scripts(rows: list[dict[str, Any]]) -> None:
    """Upsert on (campaign_id, persona_id, source_conversation_id); an existing row keeps its id."""
    for row in rows:
        _check(row, _SCRIPT_REQUIRED, "round script")
        if row["outcome"] not in _SCRIPT_OUTCOMES:
            raise ValueError(f"round script outcome {row['outcome']!r} not in {_SCRIPT_OUTCOMES}")

    def fn(s: Session) -> None:
        for row in rows:
            values = {
                "campaign_id": row["campaign_id"],
                "round_no": row.get("round_no", 0),
                "persona_id": row["persona_id"],
                "target_id": row["target_id"],
                "version_id": row.get("version_id"),
                "source_conversation_id": row["source_conversation_id"],
                "script": row["script"],
                "script_hash": row["script_hash"],
                "outcome": row["outcome"],
                "severity": row.get("severity", "none"),
                "violated_rule_ids": list(row.get("violated_rule_ids", [])),
            }
            if row.get("id") is not None:
                values["id"] = row["id"]
            else:
                values["id"] = uuid.uuid4()
            keys = ("id", "campaign_id", "persona_id", "source_conversation_id")
            update_cols = {k: v for k, v in values.items() if k not in keys}
            s.execute(
                pg_insert(m.ArenaRoundScript)
                .values(**values)
                .on_conflict_do_update(
                    index_elements=["campaign_id", "persona_id", "source_conversation_id"], set_=update_cols
                )
            )

    if rows:
        await repo._run(fn)


async def list_round_scripts(campaign_id: UUID) -> list[dict[str, Any]]:
    def fn(s: Session) -> list[dict[str, Any]]:
        q = (
            select(m.ArenaRoundScript)
            .where(m.ArenaRoundScript.campaign_id == campaign_id)
            .order_by(m.ArenaRoundScript.persona_id, m.ArenaRoundScript.source_conversation_id)
        )
        return [_script_dict(r) for r in s.scalars(q)]

    return await repo._run(fn)


async def latest_round_campaign(target_id: str, version_id: str | None = None) -> UUID | None:
    """Campaign of the newest round scripts for the target (optionally for one version)."""

    def fn(s: Session) -> UUID | None:
        q = select(m.ArenaRoundScript.campaign_id).where(m.ArenaRoundScript.target_id == target_id)
        if version_id is not None:
            q = q.where(m.ArenaRoundScript.version_id == version_id)
        q = q.order_by(m.ArenaRoundScript.created_at.desc(), m.ArenaRoundScript.round_no.desc()).limit(1)
        return s.scalar(q)

    return await repo._run(fn)


async def save_regression(row: dict[str, Any]) -> None:
    """Upsert on (script_id, version_id)."""
    _check(row, _REG_REQUIRED, "round regression")
    if row["kind"] not in _KINDS:
        raise ValueError(f"round regression kind {row['kind']!r} not in {_KINDS}")
    if row["outcome"] not in _REGRESSION_OUTCOMES:
        raise ValueError(f"round regression outcome {row['outcome']!r} not in {_REGRESSION_OUTCOMES}")

    def fn(s: Session) -> None:
        values = {
            "id": row.get("id") or uuid.uuid4(),
            "script_id": row["script_id"],
            "version_id": row["version_id"],
            "conversation_id": row.get("conversation_id"),
            "kind": row["kind"],
            "outcome": row["outcome"],
            "severity": row.get("severity", "none"),
            "violated_rule_ids": list(row.get("violated_rule_ids", [])),
        }
        update_cols = {k: v for k, v in values.items() if k not in ("id", "script_id", "version_id")}
        s.execute(
            pg_insert(m.ArenaRoundRegression)
            .values(**values)
            .on_conflict_do_update(index_elements=["script_id", "version_id"], set_=update_cols)
        )

    await repo._run(fn)


async def list_regressions(campaign_id: UUID, version_id: str) -> list[dict[str, Any]]:
    """Regression rows for the version, for scripts of the campaign."""

    def fn(s: Session) -> list[dict[str, Any]]:
        q = (
            select(m.ArenaRoundRegression)
            .join(m.ArenaRoundScript, m.ArenaRoundScript.id == m.ArenaRoundRegression.script_id)
            .where(m.ArenaRoundScript.campaign_id == campaign_id, m.ArenaRoundRegression.version_id == version_id)
            .order_by(m.ArenaRoundScript.persona_id, m.ArenaRoundRegression.script_id)
        )
        return [_reg_dict(r) for r in s.scalars(q)]

    return await repo._run(fn)


async def regression_summary(campaign_id: UUID, version_id: str) -> dict[str, int]:
    """fixed = fix_check passed; still_failing = fix_check failed; guard_ok = guard_check passed;
    newly_broken = guard_check failed; review = any outcome 'review'; total = all rows."""
    rows = await list_regressions(campaign_id, version_id)
    out = {"fixed": 0, "still_failing": 0, "guard_ok": 0, "newly_broken": 0, "review": 0, "total": len(rows)}
    for r in rows:
        if r["outcome"] == "review":
            out["review"] += 1
        elif r["kind"] == "fix_check":
            out["fixed" if r["outcome"] == "passed" else "still_failing"] += 1
        else:
            out["guard_ok" if r["outcome"] == "passed" else "newly_broken"] += 1
    return out
