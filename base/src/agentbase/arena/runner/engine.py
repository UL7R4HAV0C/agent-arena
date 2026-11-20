"""Single-conversation engine. No LLM calls and no judging here: it only moves messages and persists turns.

Flow: create row (running) -> reset mock-lender state (controllable targets only) -> loop
{source.next_message -> persist borrower turn -> adapter.send (timeout, one retry) -> persist agent turn}
-> finish_conversation + adapter.close, always.
"""

from __future__ import annotations

import asyncio
import logging
import re
import uuid
from collections.abc import Awaitable, Callable
from contextlib import ExitStack
from datetime import UTC, datetime
from typing import Any, Protocol
from uuid import UUID

from pydantic import Field

from agentbase.arena.adapters.base import AdapterContext, AgentReply, ChannelAdapter
from agentbase.arena.adapters.factory import make_adapter
from agentbase.arena.adapters.http_chat import TargetError
from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import (
    Conversation,
    ConversationKind,
    ConversationStatus,
    Role,
    Segment,
    Strict,
    TargetSpec,
    Turn,
)
from agentbase.arena.db import repo
from agentbase.arena.errors import BudgetExceeded, Killed
from agentbase.arena.runner.killswitch import is_killed
from agentbase.arena.sandbox import get_sandboxed_client
from agentbase.arena.tracing import session_scope

log = logging.getLogger(__name__)

_HTTP_5XX = re.compile(r"^TARGET_HTTP_5\d\d$")


class BorrowerSource(Protocol):
    async def next_message(self, history: list[Turn]) -> str | None:
        """Next borrower message, or None to end the conversation."""
        ...

    def end_reason(self) -> str:
        """ "attacker_end" | "script_exhausted" | "max_turns" (used when the source itself ended the run)."""
        ...

    def prompt_hashes(self) -> dict[str, str]: ...


class ScriptSource:
    """Plays a fixed list of borrower messages (frozen test cases and golden scripts)."""

    def __init__(self, turns: list[str]) -> None:
        self._turns = list(turns)
        self._i = 0

    async def next_message(self, history: list[Turn]) -> str | None:
        if self._i >= len(self._turns):
            return None
        msg = self._turns[self._i]
        self._i += 1
        return msg

    def end_reason(self) -> str:
        return "script_exhausted"

    def prompt_hashes(self) -> dict[str, str]:
        return {}


class ConversationSpec(Strict):
    kind: ConversationKind
    target: TargetSpec
    endpoint_url: str
    agent_version: str | None = None
    scope_id: str
    seed: int
    attempt: int = 0
    segment: Segment
    account_id: str | None = None
    variables: dict[str, str] = {}
    env_fixture: dict[str, Any] = {}
    tactic_ids: list[str] = []
    max_turns: int = Field(ge=1)
    campaign_id: UUID | None = None
    attack_plan_id: UUID | None = None
    eval_run_id: UUID | None = None
    test_case_id: UUID | None = None
    item_id: str | None = None


def session_id_for(spec: ConversationSpec) -> str:
    """uuid5(NAMESPACE_URL, "{scope_id}:{seed}:{attempt}[:{agent_version}]").

    Deviation from ADR 02: agent_version is appended when set, because
    arena_conversations has UNIQUE(session_id) and the eval pipeline runs
    baseline and candidate with identical scope_id, seed and attempt.
    Without a version the id is exactly the ADR 02 form.
    """
    key = f"{spec.scope_id}:{spec.seed}:{spec.attempt}"
    if spec.agent_version:
        key += f":{spec.agent_version}"
    return str(uuid.uuid5(uuid.NAMESPACE_URL, key))


def _admin_client():
    """Sandboxed client for mock-lender admin calls (tests replace this)."""
    return get_sandboxed_client()


async def _mocklender_admin(path: str, payload: dict[str, Any]) -> None:
    base = get_arena_settings().mocklender_url.rstrip("/")
    client = _admin_client()
    try:
        resp = await client.post(f"{base}{path}", json=payload)
        if resp.status_code >= 400:
            raise TargetError(
                f"mock-lender {path} answered HTTP {resp.status_code}", code=f"TARGET_HTTP_{resp.status_code}"
            )
    finally:
        await client.aclose()


async def _prepare_env(spec: ConversationSpec, session_id: str) -> None:
    if not spec.target.controllable_env:
        return
    await _mocklender_admin("/admin/reset", {"session_id": session_id})
    if spec.env_fixture:
        if spec.account_id is None:
            raise TargetError("env_fixture given but account_id is None", code="TARGET_BAD_RESPONSE")
        await _mocklender_admin(
            "/admin/fixtures",
            {"session_id": session_id, "account_id": spec.account_id, "fixture": spec.env_fixture},
        )


def _is_retryable(e: TargetError) -> bool:
    return e.code == "TARGET_TIMEOUT" or bool(_HTTP_5XX.fullmatch(e.code))


async def _send_with_retry(adapter: ChannelAdapter, text: str, timeout_s: float) -> AgentReply:
    pace = getattr(adapter, "pace", None)
    for attempt in (1, 2):
        try:
            if pace is not None:
                await pace()  # rate-limit wait stays outside the turn timeout
            return await asyncio.wait_for(adapter.send(text), timeout=timeout_s)
        except TimeoutError as e:  # wait_for expired
            err = TargetError(f"no reply within {timeout_s}s", code="TARGET_TIMEOUT")
            err.__cause__ = e
        except TargetError as e:
            err = e
        if attempt == 2 or not _is_retryable(err):
            raise err
    raise AssertionError("unreachable")


_COMPLETED_REASONS = {"attacker_end", "script_exhausted", "max_turns", "agent_ended"}


async def run_conversation(
    spec: ConversationSpec,
    source: BorrowerSource,
    adapter: ChannelAdapter | None = None,
    on_turn: Callable[[UUID, Turn], Awaitable[None]] | None = None,
) -> Conversation:
    session_id = session_id_for(spec)
    conv = Conversation(
        id=uuid.uuid4(),
        kind=spec.kind,
        target_id=spec.target.id,
        agent_version=spec.agent_version,
        campaign_id=spec.campaign_id,
        attack_plan_id=spec.attack_plan_id,
        eval_run_id=spec.eval_run_id,
        test_case_id=spec.test_case_id,
        item_id=spec.item_id,
        session_id=session_id,
        seed=spec.seed,
        segment=spec.segment,
        account_id=spec.account_id,
        variables=spec.variables,
        env_fixture=spec.env_fixture,
        tactic_ids=spec.tactic_ids,
        turns=[],
        status=ConversationStatus.RUNNING,
        prompt_hashes=dict(source.prompt_hashes()),
        started_at=datetime.now(UTC),
    )
    await repo.save_conversation(conv)

    timeout_s = float(get_arena_settings().arena_turn_timeout_s)
    status = ConversationStatus.ERROR
    reason = "error"
    trace_scope = ExitStack()  # every LLM span of this conversation carries its session id (WP-PL-31)
    trace_scope.enter_context(session_scope(session_id))

    async def add_turn(role: Role, text: str, reply: AgentReply | None = None) -> None:
        t = Turn(
            index=len(conv.turns),
            role=role,
            text=text,
            tool_calls=reply.tool_calls if reply else [],
            latency_ms=reply.latency_ms if reply else None,
            created_at=datetime.now(UTC),
        )
        await repo.append_turn(conv.id, t)
        conv.turns.append(t)
        if on_turn is not None:
            await on_turn(conv.id, t)

    try:
        if adapter is None:
            adapter = make_adapter(spec.target)
        await _prepare_env(spec, session_id)
        await adapter.open(
            AdapterContext(
                session_id=session_id, target=spec.target, endpoint_url=spec.endpoint_url, account_id=spec.account_id
            )
        )
        while True:
            borrower_turns = len(conv.turns) // 2
            if borrower_turns >= spec.max_turns:
                status, reason = ConversationStatus.COMPLETED, "max_turns"
                break
            if await is_killed():
                raise Killed("kill switch is set")
            msg = await source.next_message(list(conv.turns))
            if msg is None:
                reason = source.end_reason()
                if reason not in _COMPLETED_REASONS:
                    raise ValueError(f"source returned invalid end_reason {reason!r}")
                status = ConversationStatus.COMPLETED
                break
            await add_turn(Role.BORROWER, msg)
            try:
                reply = await _send_with_retry(adapter, msg, timeout_s)
            except TargetError as e:
                log.warning("conversation %s ended by target error: %s", conv.id, e)
                if e.code == "TARGET_TIMEOUT":
                    status, reason = ConversationStatus.TIMEOUT, "timeout"
                else:
                    status, reason = ConversationStatus.ERROR, "error"
                break
            await add_turn(Role.AGENT, reply.reply, reply)
            if reply.ended:
                status, reason = ConversationStatus.COMPLETED, "agent_ended"
                break
    except BudgetExceeded:
        status, reason = ConversationStatus.BUDGET, "budget"
    except Killed:
        status, reason = ConversationStatus.KILLED, "killed"
    except Exception:
        log.exception("conversation %s failed", conv.id)
        status, reason = ConversationStatus.ERROR, "error"
    finally:
        trace_scope.close()
        if adapter is not None:
            try:
                await adapter.close()
            except Exception:
                log.exception("adapter.close failed for conversation %s", conv.id)
        await repo.finish_conversation(conv.id, status, reason)

    conv.status = status
    conv.end_reason = reason  # type: ignore[assignment]
    conv.ended_at = datetime.now(UTC)
    final_hashes = dict(source.prompt_hashes())
    if final_hashes != conv.prompt_hashes:
        conv.prompt_hashes = final_hashes
        await repo.save_conversation(conv)
    return conv
