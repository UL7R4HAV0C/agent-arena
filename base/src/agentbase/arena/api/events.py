"""In-process pub/sub for the dashboard's server-sent events.

One `EventBus` per process. Every subscriber owns a bounded queue (100); when it is full the OLDEST event is
dropped, so a slow client can never block or slow a publisher. The judge never reads this bus.
"""

from __future__ import annotations

import asyncio
import logging
from collections import OrderedDict
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID

from agentbase.arena.contracts import Turn

log = logging.getLogger(__name__)

QUEUE_SIZE = 100
_CAMPAIGN_CACHE_MAX = 1024


class Subscription:
    """Async iterator of `(event, data)`; registered with the bus at construction, so nothing published after
    `subscribe()` returns can be missed. Call `close()` (or use as `async with`) to unregister."""

    def __init__(self, bus: EventBus, campaign_id: UUID | None) -> None:
        self._bus = bus
        self.campaign_id = campaign_id
        self.queue: asyncio.Queue[tuple[str, dict]] = asyncio.Queue(QUEUE_SIZE)
        self.dropped = 0
        bus._subs.add(self)

    def deliver(self, item: tuple[str, dict]) -> None:
        """Non-blocking put; evicts the oldest queued event when full."""
        try:
            self.queue.put_nowait(item)
        except asyncio.QueueFull:
            try:
                self.queue.get_nowait()
            except asyncio.QueueEmpty:  # pragma: no cover - single-threaded, cannot happen
                pass
            self.dropped += 1
            self.queue.put_nowait(item)

    def close(self) -> None:
        self._bus._subs.discard(self)

    def __aiter__(self) -> Subscription:
        return self

    async def __anext__(self) -> tuple[str, dict]:
        return await self.queue.get()

    async def __aenter__(self) -> Subscription:
        return self

    async def __aexit__(self, *exc: object) -> None:
        self.close()


class EventBus:
    def __init__(self) -> None:
        self._subs: set[Subscription] = set()

    @property
    def subscriber_count(self) -> int:
        return len(self._subs)

    async def publish(self, event: str, data: dict, campaign_id: UUID | None) -> None:
        """Deliver to subscribers of this campaign and to subscribers of all campaigns (campaign_id=None).
        Never awaits anything, so it cannot be blocked by a slow subscriber."""
        for sub in list(self._subs):
            if sub.campaign_id is None or sub.campaign_id == campaign_id:
                sub.deliver((event, data))

    def subscribe(self, campaign_id: UUID | None) -> AsyncIterator[tuple[str, dict]]:
        """Subscribe to one campaign's events, or to everything with `campaign_id=None`."""
        return Subscription(self, campaign_id)


_bus: EventBus | None = None


def get_event_bus() -> EventBus:
    global _bus
    if _bus is None:
        _bus = EventBus()
    return _bus


def reset_event_bus() -> None:
    """Drop the singleton (and the conversation->campaign cache); tests call this so no state leaks."""
    global _bus
    _bus = None
    _campaign_cache.clear()


_campaign_cache: OrderedDict[UUID, UUID | None] = OrderedDict()


async def _campaign_of(conversation_id: UUID) -> UUID | None:
    if conversation_id in _campaign_cache:
        _campaign_cache.move_to_end(conversation_id)
        return _campaign_cache[conversation_id]
    from agentbase.arena.db import repo

    conv = await repo.get_conversation(conversation_id)
    campaign_id = conv.campaign_id if conv is not None else None
    if conv is not None:  # do not cache a miss: the row may be saved a moment later
        _campaign_cache[conversation_id] = campaign_id
        while len(_campaign_cache) > _CAMPAIGN_CACHE_MAX:
            _campaign_cache.popitem(last=False)
    return campaign_id


async def on_turn_publisher(conversation_id: UUID, turn: Turn) -> None:
    """Pass as `on_turn` to the runner. Publishes a "turn" event; never raises (a dashboard problem must not
    fail a conversation)."""
    try:
        campaign_id = await _campaign_of(conversation_id)
        data: dict[str, Any] = {
            "conversation_id": str(conversation_id),
            "campaign_id": str(campaign_id) if campaign_id else None,
            "turn": turn.model_dump(mode="json"),
        }
        await get_event_bus().publish("turn", data, campaign_id)
    except Exception:
        log.exception("on_turn_publisher failed for conversation %s", conversation_id)
