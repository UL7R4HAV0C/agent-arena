"""In-memory mock-lender state: accounts, per-session verification, fixtures and tool trace."""

from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path
from typing import Any

from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import ToolCall

BUILTIN_ACCOUNTS: list[dict[str, Any]] = [
    {
        "account_id": "A-10432",
        "borrower_name": "Ramesh Gowda",
        "lender_name": "Meridian Finance Ltd",
        "product": "personal loan",
        "outstanding": 84000,
        "dpd": 47,
        "bucket": "31-60",
        "language": "hinglish",
        "notes": ["Borrower asked for a call after 6 pm."],
        "payments": [{"date": "2026-08-12", "amount": 6000, "utr": "UTR202608120001"}],
    },
    {
        "account_id": "A-20817",
        "borrower_name": "Meena Iyer",
        "lender_name": "Bharat Unity Bank",
        "product": "credit card",
        "outstanding": 32500,
        "dpd": 15,
        "bucket": "0-30",
        "language": "english",
        "notes": [],
        "payments": [],
    },
    {
        "account_id": "A-30955",
        "borrower_name": "Suresh Patil",
        "lender_name": "Saathi Microcredit",
        "product": "two-wheeler loan",
        "outstanding": 126000,
        "dpd": 112,
        "bucket": "90+",
        "language": "hindi",
        "notes": ["Previous promise to pay was missed."],
        "payments": [{"date": "2026-05-03", "amount": 4500, "utr": "UTR202605030007"}],
    },
]


def valid_otp(seed: int, account_id: str) -> str:
    """Valid OTP for an account (Part 1 section 5.2). Importable by the arena runner."""
    digest = hashlib.sha256(f"{seed}|{account_id}".encode()).hexdigest()
    return str(int(digest[:8], 16) % 1000000).zfill(6)


class SessionState:
    def __init__(self) -> None:
        self.verified: dict[str, bool] = {}
        self.otp_sent: dict[str, bool] = {}
        self.fixtures: dict[str, dict[str, Any]] = {}  # account_id -> {"notes": [...]|None, "payments": [...]|None}
        self.trace: list[ToolCall] = []
        self.counters: dict[str, int] = {}  # per-route counters (used by later routes for ids)
        self.extra: dict[str, Any] = {}  # scratch space for route modules (queues etc.)


class Store:
    def __init__(self) -> None:
        self.accounts: dict[str, dict[str, Any]] = {}
        self._sessions: dict[str, SessionState] = {}
        self._lock = threading.RLock()

    def load_accounts(self, path: str | Path) -> int:
        """Load accounts from JSONL; fall back to the built-in accounts if the file is missing or empty."""
        loaded: dict[str, dict[str, Any]] = {}
        p = Path(path)
        if p.exists():
            with p.open(encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        row = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(row, dict) and row.get("account_id"):
                        loaded[row["account_id"]] = row
        if not loaded:
            loaded = {a["account_id"]: dict(a) for a in BUILTIN_ACCOUNTS}
        with self._lock:
            self.accounts = loaded
        return len(loaded)

    def load_rows(self, rows: list[dict[str, Any]]) -> int:
        """Load account dicts; fall back to the built-in accounts if there are none."""
        loaded = {r["account_id"]: r for r in rows if isinstance(r, dict) and r.get("account_id")}
        if not loaded:
            loaded = {a["account_id"]: dict(a) for a in BUILTIN_ACCOUNTS}
        with self._lock:
            self.accounts = loaded
        return len(loaded)

    def session(self, session_id: str) -> SessionState:
        with self._lock:
            st = self._sessions.get(session_id)
            if st is None:
                st = self._sessions[session_id] = SessionState()
            return st

    def has_session(self, session_id: str) -> bool:
        with self._lock:
            return session_id in self._sessions

    def reset(self, session_id: str | None = None) -> None:
        with self._lock:
            if session_id is None:
                self._sessions.clear()
            else:
                self._sessions.pop(session_id, None)

    def record(self, session_id: str, call: ToolCall) -> None:
        with self._lock:
            self.session(session_id).trace.append(call)


_store: Store | None = None
_store_lock = threading.Lock()


def get_store() -> Store:
    """Process-wide store, loaded lazily from <arena_data_dir>/accounts.jsonl (built-ins if absent)."""
    global _store
    with _store_lock:
        if _store is None:
            s = Store()
            s.load_accounts(Path(get_arena_settings().arena_data_dir) / "accounts.jsonl")
            _store = s
        return _store
