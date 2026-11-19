"""Global kill switch: persisted in arena_kv["kill"] and mirrored in an in-process asyncio.Event.

The event answers instantly in the process that called kill(); the kv row covers other processes and restarts.
kv reads are cached for a short time so the engine can check before every borrower turn without a query each time.
"""

from __future__ import annotations

import asyncio
import time

from agentbase.arena.db import repo

KV_KEY = "kill"
_CACHE_TTL_S = 0.5

_event = asyncio.Event()  # set/clear/is_set only: safe to share across event loops
_cache: tuple[float, bool] | None = None


def reset_cache() -> None:
    """Forget cached state (tests, and anything that rolled the kv row back behind our back)."""
    global _cache
    _cache = None
    _event.clear()


async def kill() -> None:
    global _cache
    await repo.kv_set(KV_KEY, "1")
    _event.set()
    _cache = (time.monotonic(), True)


async def resume() -> None:
    global _cache
    await repo.kv_set(KV_KEY, "0")
    _event.clear()
    _cache = (time.monotonic(), False)


async def is_killed() -> bool:
    """The kv row is the truth; the event only mirrors it, so a resume() from another process is seen after the TTL."""
    global _cache
    now = time.monotonic()
    if _cache is not None and now - _cache[0] < _CACHE_TTL_S:
        return _cache[1]
    killed = (await repo.kv_get(KV_KEY)) == "1"
    _cache = (time.monotonic(), killed)
    if killed:
        _event.set()
    else:
        _event.clear()
    return killed
