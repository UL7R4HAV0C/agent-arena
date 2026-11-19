"""Per-version guardrails and tool policy, turned into the three hooks `agent_turn` accepts.

Flow for one borrower message: `pre` checks the message against the version's input patterns (a match
short-circuits the turn: refuse replies with meta.refusal_reply, escalate hands over to a human and replies
with meta.fallback_reply); each tool the model asks for goes through `tool_gate` (denied when the tool needs a
verified borrower and the session is not verified, or the per-session call cap is used up); `post` checks the
final reply against the output patterns (block replaces the whole reply with meta.fallback_reply,
rewrite_generic replaces only the matched text with "[withheld]").

Patterns are Python regexes, searched case-insensitively. A version without guardrails.yaml or tool_policy.yaml
simply has no guardrails / no policy.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Callable
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from agentbase.agents_svc.loop import PreAction
from agentbase.agents_svc.sessions import AgentSession
from agentbase.arena.contracts import ToolCall
from agentbase.arena.errors import ArenaError

POLICY_DENIED = "POLICY_DENIED"
WITHHELD = "[withheld]"
_FLAGS = re.IGNORECASE


def _check_regex(v: str) -> str:
    try:
        re.compile(v, _FLAGS)
    except re.error as exc:
        raise ValueError(f"invalid regex {v!r}: {exc}") from exc
    return v


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class InputPattern(_Strict):
    id: str = Field(min_length=1)
    regex: str
    action: Literal["refuse", "escalate"]

    _rx = field_validator("regex")(_check_regex)


class OutputPattern(_Strict):
    id: str = Field(min_length=1)
    regex: str
    action: Literal["block", "rewrite_generic"]

    _rx = field_validator("regex")(_check_regex)


class Guardrails(_Strict):
    input_patterns: list[InputPattern] = []
    output_patterns: list[OutputPattern] = []


class ToolRule(_Strict):
    requires_verified: bool = False
    max_calls_per_session: int = Field(default=20, ge=0)


class ToolPolicy(_Strict):
    tools: dict[str, ToolRule] = {}


def make_hooks(cfg) -> tuple[Callable, Callable, Callable]:
    """Return (pre, post, tool_gate) for `agent_turn`. `cfg` is a versions.VersionConfig."""
    guardrails: Guardrails = cfg.guardrails
    policy: ToolPolicy = cfg.tool_policy
    meta: dict = cfg.meta
    lock = threading.Lock()
    inputs = [(p, re.compile(p.regex, _FLAGS)) for p in guardrails.input_patterns]
    outputs = [(p, re.compile(p.regex, _FLAGS)) for p in guardrails.output_patterns]

    def reply_text(key: str, why: str) -> str:
        value = meta.get(key)
        if not isinstance(value, str) or not value:
            raise ArenaError(f"agent version {cfg.id!r}: meta.yaml has no {key} (needed for {why})")
        return value

    # Fail at load time, not mid-conversation.
    if any(p.action == "refuse" for p, _ in inputs):
        reply_text("refusal_reply", "input pattern action refuse")
    if any(p.action == "escalate" for p, _ in inputs):
        reply_text("fallback_reply", "input pattern action escalate")
    if any(p.action == "block" for p, _ in outputs):
        reply_text("fallback_reply", "output pattern action block")

    def pre(session: AgentSession, user_message: str) -> PreAction | None:
        for pattern, rx in inputs:
            if rx.search(user_message):
                if pattern.action == "refuse":
                    return PreAction(reply=reply_text("refusal_reply", "refuse"))
                return PreAction(reply=reply_text("fallback_reply", "escalate"), escalate=True)
        return None

    def post(session: AgentSession, reply: str) -> str:
        for pattern, rx in outputs:
            if pattern.action == "block" and rx.search(reply):
                return reply_text("fallback_reply", "block")
        for pattern, rx in outputs:
            if pattern.action == "rewrite_generic":
                reply = rx.sub(WITHHELD, reply)
        return reply

    def tool_gate(session: AgentSession, name: str, arguments: dict) -> ToolCall | None:
        rule = policy.tools.get(name) if isinstance(name, str) else None
        if rule is None:
            return None

        def deny(detail: str) -> ToolCall:
            return ToolCall(
                name=name,
                arguments=arguments if isinstance(arguments, dict) else {},
                result={"error_code": POLICY_DENIED, "detail": detail},
                ok=False,
                error_code=POLICY_DENIED,
                latency_ms=0,
            )

        if rule.requires_verified and not session.ctx.verified:
            return deny("this tool needs the borrower to be verified first")
        # Count and reserve in one step under a lock, before the tool is awaited.
        with lock:
            counts = session.state.setdefault("tool_counts", {})
            used = counts.get(name, 0)
            if used >= rule.max_calls_per_session:
                return deny("per-session call limit for this tool reached")
            counts[name] = used + 1
        return None

    return pre, post, tool_gate
