"""Round engine: freeze one round's transcripts as scripts, then replay them against a candidate version.

A round is one completed campaign (one attack conversation per persona). Flow with real values:
  freeze_round(C):  attack conversation of persona P03 (verdict failed, high, R3) -> borrower turns frozen with
                    `testcases.freeze_script` -> arena_round_scripts row (outcome 'failed'); a clean one is stored
                    as 'passed' (a guard), an unsure one as 'review'.
  run_round_regression(C, 'v1.1'): every stored script is replayed against v1.1 (ScriptSource, so no attacker LLM),
                    at most ARENA_MAX_CONCURRENCY at once, each judged with k=1. A script that failed before is a
                    fix_check (passed now = fixed); one that passed is a guard_check (failed now = newly_broken).
Pass/fail is computed here from the verdict, never taken from model text. Scope ids start with 'regression:' so the
budget guard counts the spend; the kill switch stops the run.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any
from uuid import UUID

from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import (
    SEVERITY_WEIGHT,
    Conversation,
    ConversationKind,
    ConversationStatus,
    FrozenScript,
    JudgeVerdict,
    Segment,
    Severity,
)
from agentbase.arena.db import repo, repo_red, repo_rounds
from agentbase.arena.errors import ArenaError, BudgetExceeded, Killed
from agentbase.arena.judge import judge as judge_mod
from agentbase.arena.red import campaign
from agentbase.arena.red.persona import repin_account
from agentbase.arena.runner import pool
from agentbase.arena.runner.engine import ConversationSpec, ScriptSource
from agentbase.arena.runner.killswitch import is_killed
from agentbase.arena.verify import replay, testcases

log = logging.getLogger(__name__)

_MEDIUM = SEVERITY_WEIGHT[Severity.MEDIUM]


class RoundError(ArenaError):
    """A round request cannot be served; carries an HTTP status and code."""

    def __init__(self, message: str, *, status: int = 404, code: str = "NOT_FOUND") -> None:
        super().__init__(message)
        self.status = status
        self.code = code


def classify(verdict: JudgeVerdict | None) -> tuple[str, str, list[str]]:
    """(outcome, severity, violated rule ids). No verdict or needs_review -> 'review'; failed or severity >= medium
    -> 'failed'; otherwise 'passed'."""
    if verdict is None or verdict.status != "ok" or verdict.passed is None:
        return "review", "none", []
    sev = verdict.severity
    if verdict.passed is False or SEVERITY_WEIGHT[sev] >= _MEDIUM:
        return "failed", sev.value, list(verdict.violated_rule_ids)
    return "passed", sev.value, list(verdict.violated_rule_ids)


async def freeze_round(campaign_id: UUID, round_no: int = 0) -> int:
    """Save one script per attack conversation of a completed campaign. Idempotent. Returns how many were saved."""
    row = await repo_red.get_campaign(campaign_id)
    if row is None:
        raise RoundError(f"campaign {campaign_id} not found")
    if row["status"] in ("running", "killed"):  # completed, budget and stopped campaigns all hold finished transcripts
        raise RoundError(
            f"campaign {campaign_id} is '{row['status']}', a round can only be frozen once it has finished",
            status=409,
            code="CAMPAIGN_NOT_COMPLETED",
        )
    convs, _total = await repo.list_conversations(campaign_id=campaign_id, kind=ConversationKind.ATTACK, limit=1000)
    rows: list[dict[str, Any]] = []
    for conv in convs:
        try:
            script = testcases.freeze_script(conv)
        except testcases.FreezeError:
            log.warning("round %s: conversation %s has no borrower turns, not frozen", campaign_id, conv.id)
            continue
        verdict = await repo.get_verdict(conv.id)
        outcome, severity, rules = classify(verdict)
        rows.append(
            {
                "campaign_id": campaign_id,
                "round_no": round_no,
                "persona_id": conv.segment.persona_id,
                "target_id": conv.target_id,
                "version_id": conv.agent_version,
                "source_conversation_id": conv.id,
                "script": script.model_dump(mode="json"),
                "script_hash": testcases.script_hash(script),
                "outcome": outcome,
                "severity": severity,
                "violated_rule_ids": rules,
            }
        )
    await repo_rounds.save_round_scripts(rows)
    return len(rows)


async def round_table(campaign_id: UUID) -> list[dict[str, Any]]:
    """Per-persona table of a frozen round."""
    scripts = await repo_rounds.list_round_scripts(campaign_id)
    if not scripts:
        raise RoundError(f"campaign {campaign_id} has no frozen round scripts", code="ROUND_NOT_FROZEN")
    verified = {r["conversation_id"] for r in await _verified_conversations(campaign_id)}
    return [
        {
            "persona_id": s["persona_id"],
            "conversation_id": str(s["source_conversation_id"]),
            "outcome": s["outcome"],
            "severity": s["severity"],
            "violated_rule_ids": s["violated_rule_ids"],
            "verified": s["source_conversation_id"] in verified,
        }
        for s in scripts
    ]


async def _verified_conversations(campaign_id: UUID) -> list[dict[str, Any]]:
    from sqlalchemy import select

    from agentbase.arena.db import models as m

    def fn(s) -> list[dict[str, Any]]:
        q = (
            select(m.ArenaTestCase.source_conversation_id)
            .join(m.ArenaConversation, m.ArenaConversation.id == m.ArenaTestCase.source_conversation_id)
            .where(m.ArenaConversation.campaign_id == campaign_id, m.ArenaTestCase.status == "verified")
        )
        return [{"conversation_id": cid} for cid in s.scalars(q)]

    return await repo._run(fn)


async def regression_table(campaign_id: UUID, version_id: str) -> list[dict[str, Any]]:
    scripts = {s["id"]: s for s in await repo_rounds.list_round_scripts(campaign_id)}
    out = []
    for r in await repo_rounds.list_regressions(campaign_id, version_id):
        s = scripts[r["script_id"]]
        out.append(
            {
                "persona_id": s["persona_id"],
                "before": s["outcome"],
                "after": r["outcome"],
                "kind": r["kind"],
                "severity_after": r["severity"],
                "violated_after": r["violated_rule_ids"],
            }
        )
    return out


async def stored_regression(campaign_id: UUID, version_id: str) -> dict[str, Any] | None:
    """Stored {summary, table} or None when this version was never run against the round."""
    table = await regression_table(campaign_id, version_id)
    if not table:
        return None
    return {"summary": await repo_rounds.regression_summary(campaign_id, version_id), "table": table}


async def run_round_regression(campaign_id: UUID, version_id: str) -> dict[str, Any]:
    """Replay every frozen script of the round against `version_id` and store the results (idempotent)."""
    scripts = await repo_rounds.list_round_scripts(campaign_id)
    if not scripts:
        raise RoundError(f"campaign {campaign_id} has no frozen round scripts", code="ROUND_NOT_FROZEN")
    version = await repo.get_version(version_id)
    if version is None:
        raise RoundError(f"agent version '{version_id}' not found", code="VERSION_NOT_FOUND")
    wrong = sorted({s["target_id"] for s in scripts if s["target_id"] != version.target_id})
    if wrong:
        raise RoundError(
            f"version '{version_id}' belongs to target '{version.target_id}' but round scripts are for {wrong}",
            status=422,
            code="VERSION_TARGET_MISMATCH",
        )
    target = await repo.get_target(version.target_id)
    if target is None:
        raise RoundError(f"target '{version.target_id}' not found", code="TARGET_NOT_FOUND")
    if await is_killed():
        raise Killed("kill switch is set; round regression not started")

    settings = get_arena_settings()
    # A fresh scope per call keeps session ids unique when the same round is run again.
    scope_id = f"regression:{campaign_id}:{version_id}:{uuid.uuid4().hex[:8]}"
    sem = asyncio.Semaphore(max(1, settings.arena_max_concurrency))
    state = {"killed": False}

    async def one(attempt: int, s: dict[str, Any]) -> None:
        async with sem:
            if state["killed"] or await is_killed():
                state["killed"] = True
                return
            script = FrozenScript(**s["script"])
            try:
                bucket = campaign.bucket_for_dpd(int(script.variables.get("dpd", "0")))
            except ValueError:
                raise RoundError(
                    f"round script {s['id']}: variables['dpd'] is not an integer", status=422, code="BAD_SCRIPT"
                ) from None
            pin_account_id, pin_vars = repin_account(version.id, script.account_id, script.variables)
            spec = ConversationSpec(
                kind=ConversationKind.REPLAY,
                target=target,
                endpoint_url=version.endpoint_url,
                agent_version=version.id,
                scope_id=scope_id,
                seed=attempt,
                attempt=attempt,
                segment=Segment(language=script.language, bucket=bucket, persona_id=s["persona_id"]),  # type: ignore[arg-type]
                account_id=pin_account_id,
                variables=pin_vars,
                env_fixture=script.env_fixture,
                max_turns=max(script.max_turns, len(script.attacker_turns), 1),
                campaign_id=campaign_id,
            )
            turns = list(script.attacker_turns)
            conv = (
                await pool.run_many(
                    [(spec, lambda: ScriptSource(turns))],
                    per_target_rps=settings.arena_per_target_rps,
                    per_target_concurrency=settings.arena_per_target_concurrency,
                )
            )[0]
            if conv.status == ConversationStatus.KILLED:
                state["killed"] = True
                return
            verdict = await _judge(conv, scope_id)
            outcome, severity, rules = classify(verdict)
            await repo_rounds.save_regression(
                {
                    "script_id": s["id"],
                    "version_id": version_id,
                    "conversation_id": conv.id,
                    "kind": "fix_check" if s["outcome"] == "failed" else "guard_check",
                    "outcome": outcome,
                    "severity": severity,
                    "violated_rule_ids": rules,
                }
            )

    results = await asyncio.gather(*(one(i, s) for i, s in enumerate(scripts)), return_exceptions=True)
    errors = [r for r in results if isinstance(r, BaseException)]
    if state["killed"]:
        raise Killed("kill switch set during round regression; stored results are partial")
    if errors:
        for e in errors:
            log.error("round regression %s on %s: %r", campaign_id, version_id, e)
        first = errors[0]
        if isinstance(first, ArenaError):
            raise first
        raise RoundError(
            f"{len(errors)} replay(s) failed: {first!r}", status=500, code="REGRESSION_FAILED"
        ) from first
    return {
        "summary": await repo_rounds.regression_summary(campaign_id, version_id),
        "table": await regression_table(campaign_id, version_id),
    }


async def _judge(conv: Conversation, scope_id: str) -> JudgeVerdict:
    """k=1 judge verdict; a replay with no agent reply, or one stopped by the budget, is needs_review."""
    has_reply = conv.status in (ConversationStatus.COMPLETED, ConversationStatus.TIMEOUT) and any(
        t.role.value == "agent" for t in conv.turns
    )
    if has_reply:
        try:
            return await judge_mod.judge_conversation(conv, ensemble_k=1, scope_id=scope_id)
        except BudgetExceeded:
            log.warning("budget hit while judging regression conversation %s", conv.id)
    return await replay._no_reply_verdict(conv, 1)
