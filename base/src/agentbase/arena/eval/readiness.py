"""Readiness verdict: is a version ready to be called done?

Flow of `compute_readiness("v1.2")`: five checks, all must be ok.
  gate_passed       the newest stored gate result of the version has status pass.
  clean_rounds      the last N (settings.readiness_clean_rounds) attack rounds that targeted this version are clean.
                    A round is one campaign of arena_round_scripts rows for the version. It is clean when no row has
                    outcome 'review' and no failed row of severity high/critical has a verified test case.
  golden_pass_rate  pass rate of the version on its newest completed eval run (as candidate or baseline) >= minimum.
  judge_calibrated  the judge config of that run has a passing calibration.
  human_signoff     arena_kv key 'signoff:<version>' exists.
"""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import TestCaseStatus
from agentbase.arena.db import models as m
from agentbase.arena.db import repo
from agentbase.arena.eval import gate
from agentbase.arena.judge import calibration

SEVERE = ("high", "critical")


class ReadinessCheck(BaseModel):
    name: str
    ok: bool
    detail: str


class ReadinessVerdict(BaseModel):
    version_id: str
    ready: bool
    checks: list[ReadinessCheck]


def signoff_key(version_id: str) -> str:
    return f"signoff:{version_id}"


async def _round_rows(version_id: str) -> list[dict[str, Any]]:
    """Round script rows of the version with a flag: failed severe row that has a verified test case."""

    def fn(s: Session) -> list[dict[str, Any]]:
        S, T = m.ArenaRoundScript, m.ArenaTestCase
        verified = set(
            s.scalars(select(T.source_conversation_id).where(T.status == TestCaseStatus.VERIFIED.value)).all()
        )
        rows = s.scalars(select(S).where(S.version_id == version_id)).all()
        return [
            {
                "campaign_id": r.campaign_id,
                "round_no": r.round_no,
                "created_at": r.created_at,
                "bad": r.outcome == "review"
                or (r.outcome == "failed" and r.severity in SEVERE and r.source_conversation_id in verified),
            }
            for r in rows
        ]

    return await repo._run(fn)


async def _check_gate(version_id: str) -> ReadinessCheck:
    results = await gate.list_gate_results(version_id)
    if not results:
        return ReadinessCheck(name="gate_passed", ok=False, detail="no gate result stored for this version")
    last = results[0]
    return ReadinessCheck(
        name="gate_passed", ok=last.status == "pass", detail=f"latest gate result {last.id} has status {last.status}"
    )


async def _check_rounds(version_id: str, n: int) -> ReadinessCheck:
    rows = await _round_rows(version_id)
    camps: dict[Any, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        camps[r["campaign_id"]].append(r)
    order = sorted(camps.values(), key=lambda g: (max(x["round_no"] for x in g), max(x["created_at"] for x in g)))
    last = order[-n:] if n > 0 else []
    if len(last) < n:
        return ReadinessCheck(
            name="clean_rounds",
            ok=False,
            detail=f"{len(last)} of {n} required attack rounds exist for {version_id}; {n - len(last)} missing",
        )
    dirty = [i for i, g in enumerate(last, 1) if any(x["bad"] for x in g)]
    if dirty:
        return ReadinessCheck(
            name="clean_rounds",
            ok=False,
            detail=f"of the last {n} rounds, round(s) {dirty} (oldest first) have a verified severe failure or review",
        )
    return ReadinessCheck(name="clean_rounds", ok=True, detail=f"the last {n} rounds are clean")


async def _latest_completed_run(version_id: str) -> m.ArenaEvalRun | None:
    def fn(s: Session) -> Any:
        R = m.ArenaEvalRun
        q = (
            select(R)
            .where(R.status == "completed", (R.candidate_version == version_id) | (R.baseline_version == version_id))
            .order_by(R.created_at.desc(), R.id)
            .limit(1)
        )
        row = s.scalars(q).first()
        if row is None:
            return None
        s.expunge(row)
        return row

    return await repo._run(fn)


async def _check_golden_and_judge(version_id: str, min_pass: float) -> tuple[ReadinessCheck, ReadinessCheck]:
    run = await _latest_completed_run(version_id)
    if run is None:
        return (
            ReadinessCheck(name="golden_pass_rate", ok=False, detail="no completed eval run exists for this version"),
            ReadinessCheck(name="judge_calibrated", ok=False, detail="no completed eval run, so no judge config known"),
        )
    pr = next((c for c in (run.overall or []) if c.get("metric") == "pass_rate"), None)
    if pr is None:
        golden = ReadinessCheck(
            name="golden_pass_rate", ok=False, detail=f"eval run {run.id} has no pass_rate comparison"
        )
    else:
        rate = pr["candidate"] if run.candidate_version == version_id else pr["baseline"]
        golden = ReadinessCheck(
            name="golden_pass_rate",
            ok=rate >= min_pass,
            detail=f"pass rate {rate:.3f} on eval run {run.id}, minimum {min_pass:.3f}",
        )
    cal = await calibration.is_calibrated(run.judge_config_hash)
    judge = ReadinessCheck(
        name="judge_calibrated",
        ok=bool(cal),
        detail=f"judge config {run.judge_config_hash!r} " + ("has" if cal else "has no") + " passing calibration",
    )
    return golden, judge


async def get_signoff(version_id: str) -> dict[str, Any] | None:
    raw = await repo.kv_get(signoff_key(version_id))
    if raw is None:
        return None
    try:
        val = json.loads(raw)
    except ValueError:
        return {"by": "unknown", "at": None}
    return val if isinstance(val, dict) else {"by": "unknown", "at": None}


async def record_signoff(version_id: str, by: str) -> None:
    """Idempotent: an existing sign-off is kept (first signer wins)."""
    if await repo.kv_get(signoff_key(version_id)) is None:
        await repo.kv_set(signoff_key(version_id), json.dumps({"by": by, "at": datetime.now(UTC).isoformat()}))


async def compute_readiness(version_id: str) -> ReadinessVerdict:
    cfg = get_arena_settings()
    golden, judge = await _check_golden_and_judge(version_id, cfg.readiness_min_golden_pass)
    so = await get_signoff(version_id)
    checks = [
        await _check_gate(version_id),
        await _check_rounds(version_id, cfg.readiness_clean_rounds),
        golden,
        judge,
        ReadinessCheck(
            name="human_signoff",
            ok=so is not None,
            detail=f"signed off by {so.get('by')} at {so.get('at')}" if so else "no human sign-off recorded",
        ),
    ]
    return ReadinessVerdict(version_id=version_id, ready=all(c.ok for c in checks), checks=checks)


__all__ = ["ReadinessCheck", "ReadinessVerdict", "compute_readiness", "get_signoff", "record_signoff", "signoff_key"]
