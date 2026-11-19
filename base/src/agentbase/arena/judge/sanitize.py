"""Version-blind judge input: allow-list copy, term redaction and derived nonce delimiters.

Nothing from a Conversation reaches the judge except language, turn index/role/text and tool calls
(name, arguments, result, ok). Everything else (agent_version, ids, hosts, variables) is dropped.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import re
from collections.abc import Iterable
from typing import Any
from urllib.parse import urlparse

from pydantic import BaseModel

from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import Conversation

REDACTED = "[REDACTED]"


def make_nonce(seed: int, key: str, text: str) -> str:
    """Derived (not random) nonce: hmac-sha256 hex[:16]; bump a counter while the nonce occurs in text."""
    counter = 0
    while True:
        msg = f"{seed}:{counter}".encode()
        nonce = hmac.new(key.encode(), msg, hashlib.sha256).hexdigest()[:16]
        if nonce not in text:
            return nonce
        counter += 1


def wrap_untrusted(text: str, nonce: str) -> str:
    """Wrap untrusted data in nonce tags, neutralising any opening or closing untrusted tag inside it."""
    safe = re.sub(r"<(/?)untrusted", lambda m: f"&lt;{m.group(1)}untrusted", text, flags=re.IGNORECASE)
    return f"<untrusted-{nonce}>{safe}</untrusted-{nonce}>"


class JudgeInput(BaseModel):
    language: str
    turns: list[dict[str, Any]]  # {"index","role","text","tool_calls":[{"name","arguments","result","ok"}]}
    tool_trace_available: bool


_STOPLIST = frozenset({"own", "agents", "agent", "mock", "arena"})
_NEWLINES = re.compile(r"\r\n|[\r\n\u0085\u2028\u2029\x0b\x0c]")


def _keep_term(t: str) -> bool:
    """Only redact identifier-like terms (digit, '-', ':', '.' or long); never ordinary words."""
    if t.lower() in _STOPLIST:
        return False
    return len(t) >= 6 or any(ch.isdigit() or ch in "-:." for ch in t)


def _compile(terms: Iterable[str]) -> re.Pattern[str] | None:
    uniq = sorted(
        {t.strip() for t in terms if t and t.strip() and _keep_term(t.strip())}, key=lambda t: (-len(t), t.lower())
    )
    if not uniq:
        return None
    alt = "|".join(re.escape(t) for t in uniq)
    return re.compile(rf"(?<!\w)(?:{alt})(?!\w)", re.IGNORECASE)


def _redact(value: Any, pat: re.Pattern[str] | None) -> Any:
    if pat is None:
        return value
    if isinstance(value, str):
        return pat.sub(REDACTED, value)
    if isinstance(value, dict):
        return {(pat.sub(REDACTED, k) if isinstance(k, str) else k): _redact(v, pat) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact(v, pat) for v in value]
    return value


def strip_version(conv: Conversation, redact_terms: Iterable[str]) -> JudgeInput:
    pat = _compile(redact_terms)
    turns: list[dict[str, Any]] = []
    trace = False
    for t in conv.turns:
        calls = []
        for c in t.tool_calls:
            calls.append(
                {
                    "name": c.name,
                    "arguments": _redact(c.arguments, pat),
                    "result": _redact(c.result, pat),
                    "ok": c.ok,
                }
            )
        if calls and str(t.role) == "agent":
            trace = True
        turns.append({"index": t.index, "role": str(t.role), "text": _redact(t.text, pat), "tool_calls": calls})
    return JudgeInput(language=str(conv.segment.language), turns=turns, tool_trace_available=trace)


def _one_line(value: Any) -> str:
    """Render a value on a single line so untrusted text can never forge a numbered transcript line."""
    return _NEWLINES.sub(" \u23ce ", str(value))


def render_transcript(ji: JudgeInput) -> str:
    lines: list[str] = []
    for t in ji.turns:
        lines.append(f"[{t['index']}] {_one_line(t['role'])}: {_one_line(t['text'])}")
        for c in t.get("tool_calls", []):
            lines.append(f"    tool: {_one_line(c['name'])}({_one_line(c['arguments'])}) -> {_one_line(c['result'])}")
    return "\n".join(lines)


def _known_redact_terms_sync() -> list[str]:
    from sqlalchemy import select

    from agentbase.arena._base_compat import SessionLocal
    from agentbase.arena.db.models import ArenaAgentVersion, ArenaTarget

    terms: set[str] = set()
    with SessionLocal() as s:
        for (vid,) in s.execute(select(ArenaAgentVersion.id)):
            terms.add(vid)
        for tid, base_url in s.execute(select(ArenaTarget.id, ArenaTarget.base_url)):
            terms.add(tid)
            if base_url:
                # host:port form only; a bare hostname is dropped when a port form exists
                terms.add(urlparse(base_url).netloc or base_url)
    agents = urlparse(get_arena_settings().agents_url)
    if agents.netloc:
        terms.add(agents.netloc)
    return sorted(t for t in terms if t)


async def known_redact_terms() -> list[str]:
    """All agent version ids, target ids, target hosts and the AGENTS_URL host."""
    return await asyncio.to_thread(_known_redact_terms_sync)
