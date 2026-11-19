"""LLM provider abstraction: one protocol, per-role clients (Part 1, ADR 09)."""

from __future__ import annotations

from typing import Any, Literal, Protocol

from agentbase.arena.contracts import Strict, ToolCall

LLMRole = Literal["agent", "attacker", "coach", "patcher", "judge", "simulator"]


class LLMMessage(Strict):
    role: Literal["system", "user", "assistant", "tool"]
    content: str
    tool_call_id: str | None = None


class LLMRequest(Strict):
    role: LLMRole
    messages: list[LLMMessage]
    temperature: float = 0.0
    max_output_tokens: int = 1024
    json_schema: dict[str, Any] | None = None
    tools: list[dict[str, Any]] = []
    seed: int | None = None
    scope_id: str  # campaign id or eval run id, for budgeting


class LLMResponse(Strict):
    text: str
    tool_calls: list[ToolCall] = []
    input_tokens: int
    output_tokens: int
    refused: bool = False
    provider: str
    model: str


class LLMClient(Protocol):
    async def complete(self, req: LLMRequest) -> LLMResponse: ...

    async def embed(self, texts: list[str]) -> list[list[float]]: ...
