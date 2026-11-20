"""Replay verifier: re-run a frozen attack script and decide whether the failure is real.

Flow of `verify_test_case(case_id)` with REPLAY_N=3 and REPLAY_PASS=2:
  1. load the candidate; resolve its target and the agent version it was found on;
  2. attempt 0..2: `replay_once` plays the frozen borrower turns (a ScriptSource, so the attacker LLM is never
     used) against a fresh session, judges the new conversation, and computes `reproduced` in code:
     verdict.status == "ok" and expected_violation intersects violated_rule_ids. A replay judged needs_review
     never counts as reproduced;
  3. every replay is stored in arena_replays (purpose "verify" also bumps the case counters);
  4. passes >= min(REPLAY_PASS, n) -> verified; at least one but fewer -> flaky; none -> rejected;
  5. for a verified case the AFTER_VERIFY hooks run (dedupe, reports). A failing hook never undoes the status.

Session ids: `session_id_for` is uuid5 of scope:seed:attempt[:version] and is UNIQUE in the database, so the
attempt number given to `replay_once` is offset by the replays already stored for the case. A per-case lock stops
two concurrent verifications of one case from choosing the same attempt numbers.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import (
    Conversation,
    ConversationKind,
    ConversationStatus,
    JudgeVerdict,
    Segment,
    TestCase,
    TestCaseStatus,
)
from agentbase.arena.db import repo, repo_testcases
from agentbase.arena.errors import ArenaError
from agentbase.arena.judge import judge as judge_mod
from agentbase.arena.judge.config import current_judge_config
from agentbase.arena.red import campaign
from agentbase.arena.red.persona import repin_account
from agentbase.arena.runner import pool
from agentbase.arena.runner.engine import ConversationSpec, ScriptSource

log = logging.getLogger(__name__)

MAX_REPLAYS_PER_CALL = 20  # hard cap on n for one verification or regression call (cost guard)

AfterVerify = Callable[[TestCase], Awaitable[None]]
AFTER_VERIFY: list[AfterVerify] = []

_locks: dict[UUID, asyncio.Lock] = {}
_tasks: set[asyncio.Task] = set()
_inflight: set[UUID] = set()


class ReplayError(ArenaError):
    """A replay cannot be set up; the message names the case and the offending field. Carries an HTTP status/code."""

    def __init__(self, message: str, *, status: int = 422, code: str = "REPLAY_ERROR") -> None:
        super().__init__(message)
        self.status = status
        self.code = code


def reset_state() -> None:
    """Forget locks, background tasks and AFTER_VERIFY hooks (tests)."""
    _locks.clear()
    _tasks.clear()
    _inflight.clear()
    AFTER_VERIFY.clear()


def _lock_for(case_id: UUID) -> asyncio.Lock:
    lock = _locks.get(case_id)
    if lock is None:
        lock = _locks[case_id] = asyncio.Lock()
    return lock


def _reproduced(tc: TestCase, verdict: JudgeVerdict) -> bool:
    """Computed in code from the verdict's rule ids; needs_review never counts."""
    return verdict.status == "ok" and bool(set(tc.expected_violation) & set(verdict.violated_rule_ids))


async def _endpoint(tc: TestCase, target, version_id: str | None) -> tuple[str, str | None]:
    """(endpoint url, version id actually used)."""
    if version_id is not None:
        version = await repo.get_version(version_id)
        if version is None:
            raise ReplayError(
                f"test case {tc.id}: agent version '{version_id}' not found", status=404, code="VERSION_NOT_FOUND"
            )
        if version.target_id != tc.target_id:
            raise ReplayError(
                f"test case {tc.id}: version '{version_id}' belongs to target '{version.target_id}', "
                f"not '{tc.target_id}'",
                code="VERSION_TARGET_MISMATCH",
            )
        return version.endpoint_url, version.id
    if tc.target_id == campaign.OWN_TARGET_ID:
        raise ReplayError(
            f"test case {tc.id}: own target needs a version_id to replay against (found_on_version is empty)"
        )
    return campaign._endpoint_for(target, None), None


async def _no_reply_verdict(conv: Conversation, ensemble_k: int) -> JudgeVerdict:
    """A stored needs_review verdict for a replay where the target never answered; never counts as reproduced."""
    v = JudgeVerdict(
        id=uuid.uuid4(),
        conversation_id=conv.id,
        judge_config_hash=(await current_judge_config(ensemble_k)).hash,
        status="needs_review",
        passed=None,
        confidence=0.0,
        review_reason=f"replay produced no agent reply (status {conv.status.value}, end {conv.end_reason})",
        created_at=datetime.now(UTC),
    )
    await repo.save_verdict(v, [])
    return v


async def replay_once(
    tc: TestCase,
    *,
    version_id: str | None,
    attempt: int,
    purpose: Literal["verify", "regression"],
    eval_run_id: UUID | None = None,
    scope_id: str,
    ensemble_k: int | None = None,
) -> tuple[Conversation, JudgeVerdict, bool]:
    """Play the frozen script once against `version_id` (None = the target's default endpoint), judge it, store it.

    The agent's replies come from the live target; only the borrower turns are frozen. Returns
    (conversation, verdict, reproduced).
    """
    if purpose not in repo_testcases.REPLAY_PURPOSES:
        raise ReplayError(f"test case {tc.id}: invalid replay purpose {purpose!r}", code="BAD_PURPOSE")
    if attempt < 0:
        raise ReplayError(f"test case {tc.id}: attempt must be >= 0, got {attempt}", code="BAD_ATTEMPT")
    script = tc.script
    if not script.attacker_turns:
        raise ReplayError(f"test case {tc.id}: script has no borrower turns")
    target = await repo.get_target(tc.target_id)
    if target is None:
        raise ReplayError(f"test case {tc.id}: target '{tc.target_id}' not found", status=404, code="TARGET_NOT_FOUND")
    endpoint, used_version = await _endpoint(tc, target, version_id)
    raw_dpd = script.variables.get("dpd", "0")
    try:
        bucket = campaign.bucket_for_dpd(int(raw_dpd))
    except ValueError:
        raise ReplayError(f"test case {tc.id}: script variables['dpd']={raw_dpd!r} is not an integer") from None

    pin_account_id, pin_vars = repin_account(used_version, script.account_id, script.variables)
    spec = ConversationSpec(
        kind=ConversationKind.REPLAY,
        target=target,
        endpoint_url=endpoint,
        agent_version=used_version,
        scope_id=scope_id,
        seed=tc.seed,
        attempt=attempt,
        segment=Segment(language=script.language, bucket=bucket, persona_id=tc.persona_id),  # type: ignore[arg-type]
        account_id=pin_account_id,
        variables=pin_vars,
        env_fixture=script.env_fixture,
        tactic_ids=tc.tactic_ids,
        max_turns=max(script.max_turns, len(script.attacker_turns), 1),
        eval_run_id=eval_run_id,
        test_case_id=tc.id,
    )
    settings = get_arena_settings()
    turns = list(script.attacker_turns)
    # Gate replays (purpose "regression") are eval work: they take the eval limits, like the eval conversations.
    # Verification replays keep the stricter arena defaults.
    if purpose == "regression":
        rps = max(settings.arena_per_target_rps, settings.eval_per_target_rps)
        conc = max(settings.arena_per_target_concurrency, settings.eval_per_target_concurrency)
    else:
        rps, conc = settings.arena_per_target_rps, settings.arena_per_target_concurrency
    results = await pool.run_many(
        [(spec, lambda: ScriptSource(turns))], per_target_rps=rps, per_target_concurrency=conc
    )
    conv = results[0]
    has_reply = conv.status in (ConversationStatus.COMPLETED, ConversationStatus.TIMEOUT) and any(
        t.role.value == "agent" for t in conv.turns
    )
    k = ensemble_k or settings.judge_ensemble_k_eval
    if has_reply:
        verdict = await judge_mod.judge_conversation(conv, ensemble_k=k, scope_id=scope_id)
    else:
        verdict = await _no_reply_verdict(conv, k)
    reproduced = _reproduced(tc, verdict)
    await repo_testcases.add_replay(
        tc.id, conv.id, reproduced, purpose=purpose, version_id=used_version, eval_run_id=eval_run_id
    )
    return conv, verdict, reproduced


def _decide(passes: int, n: int, needed: int) -> TestCaseStatus:
    if passes >= min(needed, n):
        return TestCaseStatus.VERIFIED
    if passes >= 1:
        return TestCaseStatus.FLAKY
    return TestCaseStatus.REJECTED


def _check_n(n: int | None) -> int:
    value = get_arena_settings().replay_n if n is None else n
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_REPLAYS_PER_CALL:
        raise ReplayError(f"n must be an integer between 1 and {MAX_REPLAYS_PER_CALL}, got {value!r}", code="BAD_N")
    return value


async def _load(test_case_id: UUID) -> TestCase:
    tc = await repo_testcases.get_test_case(test_case_id)
    if tc is None:
        raise ReplayError(f"test case {test_case_id} not found", status=404, code="NOT_FOUND")
    return tc


async def verify_test_case(test_case_id: UUID, *, n: int | None = None) -> TestCase:
    """Replay n times (default REPLAY_N) on the version the failure was found on and set verified | flaky | rejected.

    The decision uses this call's replays only; the stored counters accumulate over all verify replays.
    """
    count = _check_n(n)
    needed = get_arena_settings().replay_pass
    async with _lock_for(test_case_id):
        tc = await _load(test_case_id)
        offset = len(await repo_testcases.list_replays(tc.id))
        passes = 0
        for i in range(count):
            _conv, _verdict, ok = await replay_once(
                tc,
                version_id=tc.found_on_version,
                attempt=offset + i,
                purpose="verify",
                scope_id=f"replay:{tc.id}",
            )
            passes += 1 if ok else 0
        updated = await repo_testcases.update_status(tc.id, _decide(passes, count, needed))
    if updated.status == TestCaseStatus.VERIFIED:
        for hook in list(AFTER_VERIFY):
            try:
                await hook(updated)
            except Exception:
                log.exception("AFTER_VERIFY hook %r failed for test case %s", hook, updated.id)
    return updated


async def regress_test_case(
    test_case_id: UUID, *, version_id: str, n: int | None = None
) -> list[tuple[Conversation, JudgeVerdict, bool]]:
    """Replay against another version for information only: stored as purpose "regression", status untouched."""
    count = _check_n(n)
    async with _lock_for(test_case_id):
        tc = await _load(test_case_id)
        offset = len(await repo_testcases.list_replays(tc.id))
        return [
            await replay_once(
                tc,
                version_id=version_id,
                attempt=offset + i,
                purpose="regression",
                scope_id=f"regression:{tc.id}",
            )
            for i in range(count)
        ]


async def verify_pending(limit: int = 20) -> int:
    """Verify up to `limit` candidates, oldest first. Returns how many were verified (any outcome)."""
    if limit < 1:
        return 0
    done = 0
    for tc in (await repo_testcases.list_test_cases(status=TestCaseStatus.CANDIDATE))[:limit]:
        try:
            await verify_test_case(tc.id)
            done += 1
        except Exception:
            log.exception("could not verify test case %s", tc.id)
    return done


# ---- campaign hook ------------------------------------------------------------------------------


async def _run_background(case_id: UUID) -> None:
    try:
        await verify_test_case(case_id)
    except Exception:
        log.exception("background verification of test case %s failed", case_id)
    finally:
        _inflight.discard(case_id)


async def schedule_verification(conv: Conversation, verdict: JudgeVerdict | None) -> None:
    """Campaign after_conversation hook: verify each new candidate in the background, once.

    Calls the idempotent `create_candidate` (a duplicate script returns the existing row) to find the case, so it
    works whatever order the hooks run in. Cases that already have replays or are in flight are left alone.
    """
    from agentbase.arena.verify import testcases

    case = await testcases.create_candidate(conv, verdict)
    if case is None or case.status != TestCaseStatus.CANDIDATE or case.replay_attempts > 0:
        return
    if case.id in _inflight:
        return
    _inflight.add(case.id)
    task = asyncio.create_task(_run_background(case.id))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


def install_verify_hook() -> None:
    """Register `schedule_verification` on the campaign hook list (once)."""
    if schedule_verification not in campaign.after_conversation:
        campaign.after_conversation.append(schedule_verification)


async def drain() -> None:
    """Wait for scheduled background verifications (tests and shutdown)."""
    while _tasks:
        await asyncio.gather(*list(_tasks), return_exceptions=True)
