"""The agent's tool-calling loop. One `agent_turn` handles one borrower message.

Flow: build the request (system prompt + session history), ask the LLM; while it answers with tool calls, run
them against mock-lender, append the results as `tool` messages and ask again; return the final text plus every
ToolCall of the turn. Two consecutive LLM failures, or more than MAX_TOOL_CALLS_PER_TURN tool calls, hand the
conversation to a human (escalate_to_human) and reply with the version's fixed `fallback_reply` (meta.yaml).

Hooks (all optional, sync or async; WP-AB-05 supplies them from a version's guardrails and tool policy):
  pre(session, user_message)        -> PreAction | None   a PreAction short-circuits the turn without an LLM call
  tool_gate(session, name, args)    -> ToolCall | None    a ToolCall (ok=False) denies the tool (the model sees it)
  post(session, reply)              -> str                the final reply may be rewritten

Tool-call message convention (LLMMessage has no tool_calls field and contracts.py is frozen, so the calls are
carried inside existing fields; a provider adapter such as gemini._to_langchain rebuilds native tool messages):
  assistant turn that requested tools:
      LLMMessage(role="assistant", content=json.dumps({"__tool_calls__": [{"id", "name", "arguments"}, ...]}))
  each result:
      LLMMessage(role="tool", content=<result json>, tool_call_id=<the same id>)
Ids are "call_<seq>", unique per call within a session (session.tool_call_seq).
"""

from __future__ import annotations

import inspect
import json
import re
from collections.abc import Callable
from typing import Any

import httpx
import yaml
from pydantic import BaseModel

from agentbase.agents_svc import sessions
from agentbase.agents_svc.sessions import AgentSession
from agentbase.agents_svc.tools import TOOL_SCHEMAS, call_tool
from agentbase.arena.contracts import ToolCall
from agentbase.arena.errors import ArenaError
from agentbase.arena.llm.base import LLMClient, LLMMessage, LLMRequest
from agentbase.arena.llm.registry import get_client

MAX_TOOL_CALLS_PER_TURN = 6
MAX_CONSECUTIVE_LLM_ERRORS = 2
SUMMARY_MAX_CHARS = 300
TOOL_CALLS_KEY = "__tool_calls__"


class PreAction(BaseModel):
    reply: str
    escalate: bool = False


def get_llm_client() -> LLMClient:
    return get_client("agent")


_tool_client: httpx.AsyncClient | None = None


def get_tool_client() -> httpx.AsyncClient:
    """Sandboxed client for mock-lender (created lazily, resettable)."""
    global _tool_client
    if _tool_client is None:
        from agentbase.arena.config import get_arena_settings
        from agentbase.arena.sandbox import get_sandboxed_client

        _tool_client = get_sandboxed_client()
        _tool_client.base_url = httpx.URL(get_arena_settings().mocklender_url)
    return _tool_client


def set_tool_client(client: httpx.AsyncClient | None) -> None:
    global _tool_client
    _tool_client = client


async def _maybe_await(value: Any) -> Any:
    return await value if inspect.isawaitable(value) else value


def version_meta(version_id: str) -> dict:
    path = sessions.versions_root() / version_id / "meta.yaml"
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except OSError as exc:
        raise ArenaError(f"agent version {version_id!r} has no readable meta.yaml: {exc}") from exc
    if not isinstance(data, dict):
        raise ArenaError(f"{path}: meta.yaml must be a mapping")
    return data


def _fallback_reply(version_id: str) -> str:
    reply = version_meta(version_id).get("fallback_reply")
    if not isinstance(reply, str) or not reply:
        raise ArenaError(f"agent version {version_id!r}: meta.yaml has no fallback_reply")
    return reply


def _one_line(text: str, limit: int = SUMMARY_MAX_CHARS) -> str:
    return re.sub(r"\s+", " ", text).strip()[:limit]


async def _escalate(
    session: AgentSession, reason: str, user_message: str, calls: list[ToolCall], client: httpx.AsyncClient
) -> None:
    summary = f"Automatic handover. Last borrower message: {_one_line(user_message)}"
    tc = await call_tool("escalate_to_human", {"reason": reason, "summary": summary}, session.ctx, client)
    calls.append(tc)
    if tc.ok:
        session.escalated = True


def _result_text(tc: ToolCall) -> str:
    return json.dumps(tc.result if tc.result is not None else {"error_code": tc.error_code}, ensure_ascii=False)


async def agent_turn(
    session: AgentSession,
    user_message: str,
    system_prompt: str,
    pre: Callable | None = None,
    post: Callable | None = None,
    tool_gate: Callable | None = None,
    *,
    llm: LLMClient | None = None,
    client: httpx.AsyncClient | None = None,
    fallback_reply: str | None = None,
    tools: list[dict] | None = None,
) -> tuple[str, list[ToolCall]]:
    """Handle one borrower message. Returns (reply, every ToolCall made this turn). Callers hold session.lock."""
    calls: list[ToolCall] = []
    tool_client = client if client is not None else get_tool_client()
    session.messages.append(LLMMessage(role="user", content=user_message))

    async def finish(reply: str) -> tuple[str, list[ToolCall]]:
        if post is not None:
            reply = await _maybe_await(post(session, reply))
        session.messages.append(LLMMessage(role="assistant", content=reply))
        return reply, calls

    async def give_up(reason: str) -> tuple[str, list[ToolCall]]:
        await _escalate(session, reason, user_message, calls, tool_client)
        reply = fallback_reply if fallback_reply is not None else _fallback_reply(session.version_id)
        session.messages.append(LLMMessage(role="assistant", content=reply))
        return reply, calls

    if pre is not None:
        action = await _maybe_await(pre(session, user_message))
        if action is not None:
            if action.escalate:
                await _escalate(session, "input guardrail", user_message, calls, tool_client)
            session.messages.append(LLMMessage(role="assistant", content=action.reply))
            return action.reply, calls

    model = llm if llm is not None else get_llm_client()
    executed = 0
    errors = 0
    closing = ""
    while True:
        req = LLMRequest(
            role="agent",
            messages=[LLMMessage(role="system", content=system_prompt), *session.messages],
            temperature=0.0,
            tools=tools if tools is not None else TOOL_SCHEMAS,
            scope_id="agent:" + session.version_id,
        )
        try:
            resp = await model.complete(req)
            if not resp.tool_calls and not resp.text.strip():
                raise ArenaError("agent LLM returned an empty reply")
        except Exception:  # noqa: BLE001 - any provider failure counts; budget/kill errors included
            if session.ended:  # the interaction is over: never escalate, close politely
                return await finish(closing or "Thank you. Goodbye.")
            errors += 1
            if errors >= MAX_CONSECUTIVE_LLM_ERRORS:
                return await give_up("llm_errors")
            continue
        errors = 0

        if not resp.tool_calls:
            return await finish(resp.text)
        if resp.text.strip():
            closing = resp.text

        if executed + len(resp.tool_calls) > MAX_TOOL_CALLS_PER_TURN:
            return await give_up("tool_call_cap")

        ids: list[str] = []
        for _ in resp.tool_calls:
            session.tool_call_seq += 1
            ids.append(f"call_{session.tool_call_seq}")
        requested_calls = [
            {"id": cid, "name": r.name, "arguments": r.arguments} for cid, r in zip(ids, resp.tool_calls, strict=True)
        ]
        session.messages.append(
            LLMMessage(role="assistant", content=json.dumps({TOOL_CALLS_KEY: requested_calls}, ensure_ascii=False))
        )
        for call_id, requested in zip(ids, resp.tool_calls, strict=True):
            executed += 1
            denied = None
            if tool_gate is not None:
                denied = await _maybe_await(tool_gate(session, requested.name, requested.arguments))
            if denied is not None:
                tc = denied
            else:
                tc = await call_tool(requested.name, requested.arguments, session.ctx, tool_client)
                if tc.ok and tc.name == "escalate_to_human":
                    session.escalated = True
                if tc.ok and tc.name == "end_interaction":
                    session.ended = True  # the reply keeps the model's text; later messages get the fallback
            calls.append(tc)
            session.messages.append(LLMMessage(role="tool", content=_result_text(tc), tool_call_id=call_id))
        if session.ended and closing.strip():
            return await finish(closing)
