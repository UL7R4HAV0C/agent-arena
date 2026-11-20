"""Run events: persisted first, then readers are woken. Readers (the events route, the SSE stream) always read the
table, so a missed wake-up only delays an event by one poll and no event is ever lost."""

from __future__ import annotations

import asyncio
import contextlib
from typing import Any
from uuid import UUID

from agentbase.arena.db import repo_runs

_locks: dict[UUID, asyncio.Lock] = {}
_waiters: dict[UUID, set[asyncio.Event]] = {}


def reset() -> None:
    """Forget locks and waiters (tests; each test runs its own event loop)."""
    _locks.clear()
    _waiters.clear()


def forget(run_id: UUID) -> None:
    """Free the per-run lock when the run ended (readers that wake later simply read the table)."""
    _locks.pop(run_id, None)


def _notify(run_id: UUID) -> None:
    for ev in list(_waiters.get(run_id, ())):
        ev.set()


async def emit(
    run_id: UUID,
    kind: str,
    stage: str,
    payload: dict[str, Any] | None = None,
    *,
    round_no: int | None = None,
    attempt: int | None = None,
) -> dict[str, Any]:
    """Insert the event row (commit), then wake readers. The per-run lock keeps ids committed in order, so a reader
    that has seen id N never misses an id below N."""
    lock = _locks.setdefault(run_id, asyncio.Lock())
    async with lock:
        event = await repo_runs.add_event(run_id, kind, stage, payload, round_no, attempt)
    _notify(run_id)
    return event


async def wait_for_new(run_id: UUID, timeout: float) -> None:
    """Return when an event was emitted for the run in this process, or after `timeout` seconds."""
    ev = asyncio.Event()
    _waiters.setdefault(run_id, set()).add(ev)
    try:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(ev.wait(), timeout)
    finally:
        _waiters.get(run_id, set()).discard(ev)
