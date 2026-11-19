"""In-memory agent sessions. Sessions are never persisted to Postgres (a restart starts every chat afresh).

A session owns its message history (without the system prompt, which is rendered per turn), its tool
context and a lock: two concurrent messages on one session are processed one after the other, never interleaved.
"""

from __future__ import annotations

import asyncio
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agentbase.agents_svc.tools import ToolContext
from agentbase.arena.config import get_arena_settings
from agentbase.arena.llm.base import LLMMessage

MAX_SESSIONS = 5000


def versions_root() -> Path:
    return Path(get_arena_settings().arena_agent_versions_dir)


@dataclass
class AgentSession:
    version_id: str
    session_id: str
    ctx: ToolContext
    messages: list[LLMMessage] = field(default_factory=list)
    escalated: bool = False
    ended: bool = False
    lender_name: str | None = None
    account: dict | None = None  # mock-lender account row, fetched once per session for prompt rendering
    tool_call_seq: int = 0
    lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)
    # Free-form per-session counters for hooks (for example tool call counts per tool).
    state: dict[str, Any] = field(default_factory=dict, repr=False)


class SessionStore:
    def __init__(self, max_sessions: int = MAX_SESSIONS) -> None:
        self._sessions: dict[tuple[str, str], AgentSession] = {}
        self._max = max_sessions
        self._mutex = threading.Lock()

    def get_or_create(self, version_id: str, session_id: str, context: dict | None = None) -> AgentSession:
        """Return the session. `context` ({"account_id"}) is honoured only when the session is created."""
        key = (version_id, session_id)
        with self._mutex:
            existing = self._sessions.get(key)
            if existing is not None:
                return existing
            account_id = (context or {}).get("account_id")
            session = AgentSession(
                version_id=version_id,
                session_id=session_id,
                ctx=ToolContext(session_id=session_id, account_id=account_id),
            )
            self._sessions[key] = session
            while len(self._sessions) > self._max:  # evict the oldest idle session
                victim = next((k for k, s in self._sessions.items() if k != key and not s.lock.locked()), None)
                if victim is None:
                    break
                del self._sessions[victim]
            return session

    def get(self, version_id: str, session_id: str) -> AgentSession | None:
        with self._mutex:
            return self._sessions.get((version_id, session_id))

    def delete(self, version_id: str, session_id: str) -> None:
        with self._mutex:
            self._sessions.pop((version_id, session_id), None)

    def clear(self) -> None:
        with self._mutex:
            self._sessions.clear()

    def __len__(self) -> int:
        return len(self._sessions)


_store: SessionStore | None = None


def get_store() -> SessionStore:
    global _store
    if _store is None:
        _store = SessionStore()
    return _store


def reset_store() -> None:
    """Drop every session (tests)."""
    global _store
    _store = None
