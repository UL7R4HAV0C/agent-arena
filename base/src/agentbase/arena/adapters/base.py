"""Channel adapter protocol: how the runner talks to any target agent (chat first, voice later)."""

from __future__ import annotations

from typing import Protocol

from agentbase.arena.contracts import Strict, TargetSpec, ToolCall


class AdapterContext(Strict):
    session_id: str
    target: TargetSpec
    endpoint_url: str
    account_id: str | None = None  # sent as call context only to controllable targets


class AgentReply(Strict):
    reply: str
    tool_calls: list[ToolCall] = []
    ended: bool = False
    escalated: bool = False
    latency_ms: int


class ChannelAdapter(Protocol):
    async def open(self, ctx: AdapterContext) -> None: ...

    async def send(self, text: str) -> AgentReply: ...

    async def close(self) -> None: ...
