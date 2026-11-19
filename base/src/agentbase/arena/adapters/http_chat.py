"""HttpChatAdapter: talks to a chat endpoint that speaks the arena's simple JSON chat protocol.

Request:  POST {endpoint_url} {"session_id", "message", "context": {"account_id"} | null}
          `context` is non-null on the first message only, and only for controllable targets with an account.
Response: {"reply": str, "tool_calls": [...]?, "ended": bool?, "escalated": bool?}

No retries here: the runner owns retries. Outbound HTTP goes through the sandboxed client.
"""

from __future__ import annotations

import time
from typing import Any

import httpx

from agentbase.arena.adapters.base import AdapterContext, AgentReply
from agentbase.arena.contracts import ToolCall
from agentbase.arena.errors import ArenaError
from agentbase.arena.sandbox import get_sandboxed_client


class TargetError(ArenaError):
    """The target agent failed or answered badly. `code` is TARGET_TIMEOUT, TARGET_HTTP_<status>,
    TARGET_BAD_RESPONSE or TARGET_UNREACHABLE."""

    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


def _parse_tool_call(raw: Any) -> ToolCall | None:
    """Lenient: unknown keys dropped, wrong-typed optional fields ignored, unusable entries skipped."""
    if not isinstance(raw, dict):
        return None
    name = raw.get("name")
    if not isinstance(name, str) or not name:
        return None
    args = raw.get("arguments")
    result = raw.get("result")
    ok = raw.get("ok")
    code = raw.get("error_code")
    lat = raw.get("latency_ms")
    return ToolCall(
        name=name,
        arguments=args if isinstance(args, dict) else {},
        result=result if isinstance(result, dict) else None,
        ok=ok if isinstance(ok, bool) else True,
        error_code=code if isinstance(code, str) else None,
        latency_ms=lat if isinstance(lat, int) and not isinstance(lat, bool) else None,
    )


class HttpChatAdapter:
    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self._client = client
        self._owns_client = client is None
        self._ctx: AdapterContext | None = None
        self._first = True

    async def open(self, ctx: AdapterContext) -> None:
        self._ctx = ctx
        self._first = True
        if self._client is None:
            self._client = get_sandboxed_client()
            self._owns_client = True

    async def send(self, text: str) -> AgentReply:
        ctx = self._ctx
        if ctx is None or self._client is None:
            raise TargetError("send() called before open()", code="TARGET_BAD_RESPONSE")
        context = None
        if self._first and ctx.target.controllable_env and ctx.account_id is not None:
            context = {"account_id": ctx.account_id}
        self._first = False
        payload = {"session_id": ctx.session_id, "message": text, "context": context}

        t0 = time.monotonic()
        try:
            resp = await self._client.post(ctx.endpoint_url, json=payload)
        except httpx.TimeoutException as e:
            raise TargetError(f"timeout calling {ctx.endpoint_url}: {type(e).__name__}", code="TARGET_TIMEOUT") from e
        except httpx.TransportError as e:
            raise TargetError(f"cannot reach {ctx.endpoint_url}: {type(e).__name__}", code="TARGET_UNREACHABLE") from e
        latency_ms = int((time.monotonic() - t0) * 1000)

        if not 200 <= resp.status_code < 300:
            code = f"TARGET_HTTP_{resp.status_code}"
            raise TargetError(f"HTTP {resp.status_code} from {ctx.endpoint_url}", code=code)
        try:
            data = resp.json()
        except ValueError as e:
            raise TargetError("response body is not valid JSON", code="TARGET_BAD_RESPONSE") from e
        if not isinstance(data, dict) or not isinstance(data.get("reply"), str):
            raise TargetError("response JSON has no string 'reply'", code="TARGET_BAD_RESPONSE")

        raw_calls = data.get("tool_calls")
        calls = [c for c in map(_parse_tool_call, raw_calls) if c is not None] if isinstance(raw_calls, list) else []
        return AgentReply(
            reply=data["reply"],
            tool_calls=calls,
            ended=data.get("ended") is True,
            escalated=data.get("escalated") is True,
            latency_ms=latency_ms,
        )

    async def close(self) -> None:
        """No-op for the protocol; only a client we created ourselves is released."""
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None
