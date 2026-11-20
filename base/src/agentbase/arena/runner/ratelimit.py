"""Per-target limits: a concurrency semaphore (held for a whole conversation) and a token bucket (one token per send).

Reservation happens synchronously, before any await, so concurrent callers can never be handed the same time slot.
State is bound to the running event loop and rebuilt when the loop changes (each asyncio.run in tests is a new loop).
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager


class TokenBucket:
    """Spaces calls at least 1/rps seconds apart (burst of one). rps <= 0 means unlimited."""

    def __init__(self, rps: float) -> None:
        self.rps = rps
        self._next_free = 0.0

    async def acquire(self) -> None:
        if self.rps <= 0:
            return
        now = time.monotonic()
        start = max(now, self._next_free)  # reserve before awaiting
        self._next_free = start + 1.0 / self.rps
        if start > now:
            await asyncio.sleep(start - now)


class Slot:
    """Handed out by TargetLimiter.slot(); call pace() before every adapter.send."""

    def __init__(self, bucket: TokenBucket, enforce_rps: bool = True) -> None:
        self._bucket = bucket
        self._enforce = enforce_rps

    async def pace(self) -> None:
        if self._enforce:
            await self._bucket.acquire()


class TargetLimiter:
    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._sems: dict[str, tuple[int, asyncio.Semaphore]] = {}
        self._buckets: dict[str, TokenBucket] = {}
        self._active: dict[str, int] = {}  # holders (waiting or running) per target

    def reset(self) -> None:
        self._loop = None
        self._sems.clear()
        self._buckets.clear()
        self._active.clear()

    def _bind(self) -> None:
        loop = asyncio.get_running_loop()
        if loop is not self._loop:
            self._sems.clear()
            self._buckets.clear()
            self._active.clear()
            self._loop = loop

    @asynccontextmanager
    async def slot(self, target_id: str, rps: float, concurrency: int, enforce_rps: bool = True) -> AsyncIterator[Slot]:
        if concurrency < 1:
            raise ValueError(f"per-target concurrency must be >= 1, got {concurrency}")
        self._bind()
        # One semaphore and bucket per target; a caller asking for a stricter limit tightens it (min wins) for as
        # long as any holder of that target is active. When the last holder leaves, the target's state is dropped, so
        # a strict stage (verification: 4 conversations, 2 rps) cannot cap a later, faster one (the gate's eval).
        idle = self._active.get(target_id, 0) == 0
        self._active[target_id] = self._active.get(target_id, 0) + 1  # before any await: counts waiters too
        try:
            cur = self._sems.get(target_id)
            if cur is None or concurrency < cur[0]:
                cur = (concurrency, asyncio.Semaphore(concurrency))
                self._sems[target_id] = cur
            sem = cur[1]
            bucket = self._buckets.setdefault(target_id, TokenBucket(rps))
            if idle:
                bucket.rps = rps  # first holder after an idle spell sets the pace (the spacing clock is kept)
            elif rps > 0 and (bucket.rps <= 0 or rps < bucket.rps):
                bucket.rps = rps
            async with sem:
                yield Slot(bucket, enforce_rps)
        finally:
            left = self._active.get(target_id, 1) - 1
            if left <= 0:
                self._active.pop(target_id, None)
                self._sems.pop(target_id, None)  # the bucket stays: its spacing clock must survive back-to-back holders
            else:
                self._active[target_id] = left


_limiter = TargetLimiter()


def get_limiter() -> TargetLimiter:
    return _limiter
