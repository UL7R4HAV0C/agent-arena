"""Pooled execution of many conversations with a global cap, per-target limits, kill switch and orphan recovery."""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable, Iterable
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import func, update

from agentbase.arena.adapters.base import AdapterContext, AgentReply, ChannelAdapter
from agentbase.arena.adapters.factory import make_adapter
from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import Conversation, ConversationStatus, Turn
from agentbase.arena.db import models as m
from agentbase.arena.db import repo
from agentbase.arena.runner.engine import BorrowerSource, ConversationSpec, run_conversation, session_id_for
from agentbase.arena.runner.ratelimit import Slot, get_limiter

log = logging.getLogger(__name__)

Job = tuple[ConversationSpec, Callable[[], BorrowerSource]]

_global: tuple[asyncio.AbstractEventLoop, int, asyncio.Semaphore] | None = None


def reset_state() -> None:
    """Drop the global semaphore and per-target limiter state (tests)."""
    global _global
    _global = None
    get_limiter().reset()


def _global_sem(size: int) -> asyncio.Semaphore:
    global _global
    loop = asyncio.get_running_loop()
    if _global is None or _global[0] is not loop or _global[1] != size:
        _global = (loop, size, asyncio.Semaphore(size))
    return _global[2]


class _PacedAdapter:
    """Wraps a ChannelAdapter; the engine calls pace() (one rate-limit token) before every timed send."""

    def __init__(self, inner: ChannelAdapter, slot: Slot) -> None:
        self._inner = inner
        self._slot = slot

    async def open(self, ctx: AdapterContext) -> None:
        await self._inner.open(ctx)

    async def pace(self) -> None:
        """Take one rate-limit token; the engine calls it before the timed send."""
        await self._slot.pace()

    async def send(self, text: str) -> AgentReply:
        return await self._inner.send(text)

    async def close(self) -> None:
        await self._inner.close()


def _build_adapter(spec: ConversationSpec) -> ChannelAdapter:
    """Seam for tests: how the pool builds the adapter for a spec."""
    return make_adapter(spec.target)


async def _failed_conversation(spec: ConversationSpec, source_hashes: dict[str, str]) -> Conversation:
    """Conversation record for a job that failed before or outside run_conversation."""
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
        session_id=session_id_for(spec),
        seed=spec.seed,
        segment=spec.segment,
        account_id=spec.account_id,
        variables=spec.variables,
        env_fixture=spec.env_fixture,
        tactic_ids=spec.tactic_ids,
        turns=[],
        status=ConversationStatus.ERROR,
        end_reason="error",
        prompt_hashes=source_hashes,
        started_at=datetime.now(UTC),
        ended_at=datetime.now(UTC),
    )
    try:
        await repo.save_conversation(conv)
    except Exception:
        log.exception("could not persist failed conversation for session %s", conv.session_id)
    return conv


async def _run_job(
    job: Job,
    per_target_rps: float,
    per_target_concurrency: int,
    on_turn: Callable[[UUID, Turn], Awaitable[None]] | None,
    on_done: Callable[[Conversation], Awaitable[None]] | None,
    enforce_rps: bool,
) -> Conversation:
    spec, source_factory = job
    try:
        # Per-target slot first, then the global one: waiting on a busy target must not hold a global slot.
        async with get_limiter().slot(
            spec.target.id, per_target_rps, per_target_concurrency, enforce_rps=enforce_rps
        ) as slot:
            async with _global_sem(get_arena_settings().arena_max_concurrency):
                source = source_factory()
                adapter = _PacedAdapter(_build_adapter(spec), slot)
                conv = await run_conversation(spec, source, adapter, on_turn)
    except Exception:
        log.exception("job for session %s failed", session_id_for(spec))
        conv = await _failed_conversation(spec, {})
    if on_done is not None:
        try:
            await on_done(conv)
        except Exception:
            log.exception("on_done failed for conversation %s", conv.id)
    return conv


async def run_many(
    jobs: Iterable[Job],
    *,
    per_target_rps: float,
    per_target_concurrency: int,
    on_done: Callable[[Conversation], Awaitable[None]] | None = None,
    on_turn: Callable[[UUID, Turn], Awaitable[None]] | None = None,
    enforce_rps_in_fake: bool = False,
) -> list[Conversation]:
    """Run all jobs concurrently under the limits; results come back in job order and one failure never cancels others.

    In ARENA_LLM_MODE=fake the per-target rps pacing is skipped (tests must not wait on a clock) unless
    enforce_rps_in_fake=True. Concurrency caps always apply.
    """
    enforce = enforce_rps_in_fake or get_arena_settings().arena_llm_mode != "fake"
    tasks = [
        asyncio.create_task(_run_job(j, per_target_rps, per_target_concurrency, on_turn, on_done, enforce))
        for j in jobs
    ]
    return list(await asyncio.gather(*tasks))


async def mark_orphans() -> int:
    """Conversations left 'running' by a dead process become status error / end_reason error. Returns the count."""

    def fn(s) -> int:
        res = s.execute(
            update(m.ArenaConversation)
            .where(m.ArenaConversation.status == ConversationStatus.RUNNING.value)
            .values(status=ConversationStatus.ERROR.value, end_reason="error", ended_at=func.now())
        )
        return res.rowcount or 0

    n = await repo._run(fn)
    if n:
        log.warning("marked %d orphaned running conversations as error", n)
    return n


async def startup() -> None:
    """Arena app startup hook (wired by the admin routes)."""
    await mark_orphans()
