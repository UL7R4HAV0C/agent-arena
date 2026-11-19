"""Conversation list/detail routes and the server-sent event stream (Part 1, section 5)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from uuid import UUID

from fastapi import APIRouter, Query
from fastapi.responses import StreamingResponse

from agentbase.arena.api.deps import ArenaRoute, api_error
from agentbase.arena.api.events import Subscription, get_event_bus
from agentbase.arena.contracts import ConversationKind
from agentbase.arena.db import repo

router = APIRouter(route_class=ArenaRoute)

KEEPALIVE_S = 15.0


@router.get("/conversations")
async def list_conversations(
    campaign_id: UUID | None = None,
    eval_run_id: UUID | None = None,
    kind: ConversationKind | None = None,
    target_id: str | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> dict:
    convs, total = await repo.list_conversations(
        campaign_id=campaign_id, eval_run_id=eval_run_id, kind=kind, target_id=target_id, limit=limit, offset=offset
    )
    items = []
    for c in convs:
        d = c.model_dump(mode="json", exclude={"turns"})
        d["turn_count"] = len(c.turns)
        items.append(d)
    return {"items": items, "total": total}


@router.get("/conversations/{conversation_id}")
async def get_conversation(conversation_id: UUID) -> dict:
    conv = await repo.get_conversation(conversation_id)
    if conv is None:
        raise api_error(404, "NOT_FOUND", f"conversation {conversation_id} not found")
    verdict = await repo.get_verdict(conversation_id)
    return {
        "conversation": conv.model_dump(mode="json"),
        "verdict": verdict.model_dump(mode="json") if verdict else None,
    }


def format_sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"


async def sse_stream(sub: Subscription, keepalive_s: float | None = None) -> AsyncIterator[str]:
    """Yield SSE frames from `sub`; a comment line every `keepalive_s` seconds of silence. Always unregisters."""
    wait = KEEPALIVE_S if keepalive_s is None else keepalive_s
    try:
        yield ": connected\n\n"
        while True:
            try:
                event, data = await asyncio.wait_for(sub.__anext__(), timeout=wait)
            except TimeoutError:
                yield ": keep-alive\n\n"
                continue
            yield format_sse(event, data)
    finally:
        sub.close()


@router.get("/stream/conversations")
async def stream_conversations(campaign_id: UUID | None = None) -> StreamingResponse:
    sub = get_event_bus().subscribe(campaign_id)
    assert isinstance(sub, Subscription)
    return StreamingResponse(
        sse_stream(sub),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
