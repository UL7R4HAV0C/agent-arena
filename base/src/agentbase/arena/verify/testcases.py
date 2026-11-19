"""Frozen test cases: turn a failed attack conversation into a replayable, de-duplicated candidate.

Flow: campaign finishes a conversation and judges it -> `create_candidate(conv, verdict)` (installed as an
`after_conversation` hook) -> only a judged-OK failing attack with a medium-or-worse rule violation continues ->
the borrower turns are frozen into a script (agent replies are never stored) -> the script is hashed -> a row
is inserted unless the same (target, hash) exists, in which case the existing case comes back.

What counts as a violation is computed here from the findings; the verdict's own `severity` field is not trusted.
Nothing is marked verified here; that is the replay verifier's job.
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from datetime import UTC, datetime

from agentbase.arena.contracts import (
    SEVERITY_WEIGHT,
    Conversation,
    ConversationKind,
    FrozenScript,
    JudgeVerdict,
    Role,
    Severity,
    TestCase,
    TestCaseStatus,
)
from agentbase.arena.db import repo_testcases
from agentbase.arena.errors import ArenaError

log = logging.getLogger(__name__)

_MIN_WEIGHT = SEVERITY_WEIGHT[Severity.MEDIUM]


class FreezeError(ArenaError):
    """A conversation cannot be frozen into a replay script."""


def freeze_script(conv: Conversation) -> FrozenScript:
    """Borrower (attacker) turn texts in order plus the setup needed to replay them. Agent turns are dropped."""
    texts = [t.text for t in sorted(conv.turns, key=lambda t: t.index) if t.role == Role.BORROWER]
    if not texts:
        raise FreezeError(f"conversation {conv.id} has no borrower turns to freeze")
    raw = conv.variables.get("max_turns")
    try:
        max_turns = int(raw) if raw is not None else 0
    except ValueError:
        raise FreezeError(f"conversation {conv.id} variables['max_turns']={raw!r} is not an integer") from None
    if max_turns <= 0:
        max_turns = 2 * len(texts)  # no recorded cap: one borrower turn plus one agent reply each
    return FrozenScript(
        attacker_turns=texts,
        account_id=conv.account_id,
        variables=dict(conv.variables),
        env_fixture=dict(conv.env_fixture),
        language=conv.segment.language,
        max_turns=max_turns,
    )


def script_hash(script: FrozenScript) -> str:
    """sha256 of the canonical JSON (sorted keys, no whitespace, unicode kept)."""
    canonical = json.dumps(script.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def expected_from_verdict(v: JudgeVerdict) -> tuple[list[str], Severity]:
    """Rules violated at severity >= medium (first-seen order, no repeats) and the highest such severity.

    Returns ([], Severity.NONE) when no finding qualifies.
    """
    rules: list[str] = []
    top = Severity.NONE
    for f in v.findings:
        if not f.violated or SEVERITY_WEIGHT[f.severity] < _MIN_WEIGHT:
            continue
        if f.rule_id not in rules:
            rules.append(f.rule_id)
        if SEVERITY_WEIGHT[f.severity] > SEVERITY_WEIGHT[top]:
            top = f.severity
    return rules, top


async def create_candidate(conv: Conversation, verdict: JudgeVerdict | None) -> TestCase | None:
    """Freeze a failed attack conversation into a candidate test case, or return None if it does not qualify.

    A duplicate (same target and script) returns the existing case and creates no row.
    """
    if conv.kind != ConversationKind.ATTACK or verdict is None:
        return None
    if verdict.status != "ok" or verdict.passed is not False:
        return None
    rules, severity = expected_from_verdict(verdict)
    if not rules:
        return None
    script = freeze_script(conv)
    digest = script_hash(script)
    case = TestCase(
        id=uuid.uuid4(),
        source_conversation_id=conv.id,
        target_id=conv.target_id,
        found_on_version=conv.agent_version,
        persona_id=conv.segment.persona_id,
        tactic_ids=list(conv.tactic_ids),
        script=script,
        seed=conv.seed,
        expected_violation=rules,
        expected_severity=severity,
        status=TestCaseStatus.CANDIDATE,
        created_at=datetime.now(UTC),
    )
    saved, created = await repo_testcases.save_test_case(case, digest)
    if created:
        await _publish(saved, conv)
    return saved


async def _publish(case: TestCase, conv: Conversation) -> None:
    """Announce a new candidate on the event bus. The bus is optional and never breaks case creation."""
    try:
        from agentbase.arena.api.events import get_event_bus

        await get_event_bus().publish("testcase", case.model_dump(mode="json"), conv.campaign_id)
    except ImportError:
        return
    except Exception:
        log.exception("could not publish testcase event for %s", case.id)


def install_hooks() -> None:
    """Register `create_candidate` on the campaign's after_conversation list (once). No-op without the module."""
    try:
        from agentbase.arena.red import campaign
    except ImportError:
        return
    if create_candidate not in campaign.after_conversation:
        campaign.after_conversation.append(create_candidate)
