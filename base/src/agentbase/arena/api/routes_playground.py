"""Playground: chat with one agent version from the UI, as a borrower would.

POST   /playground/chat                                {version_id, session_id, message, account_id?} -> reply
DELETE /playground/sessions/{version_id}/{session_id}  forget a session on the agents service
GET    /playground/accounts                            accounts the UI can pick (the active version's pin first)

The arena only proxies to `{agents_url}/agents/<version>/chat` (the agents service calls the LLM itself). What the
arena can see is counted under the budget activity `playground` (one call per message, `config/budget.yaml` cap),
the endpoint is rate limited (MAX_MSGS_PER_MIN messages per minute, 429 RATE_LIMITED) and refuses while the kill
switch is set (503 KILLED).
"""

from __future__ import annotations

import logging
import re
import time
from collections import deque
from typing import Any
from uuid import UUID

import httpx
from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from agentbase.arena.api.deps import ArenaRoute, api_error
from agentbase.arena.config import get_arena_settings
from agentbase.arena.errors import BudgetExceeded

log = logging.getLogger(__name__)
router = APIRouter(route_class=ArenaRoute)

MAX_MSGS_PER_MIN = 30
CHAT_TIMEOUT_S = 90.0
ACCOUNT_CHOICES = 8
_VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
_SESSION_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
_sent: deque[float] = deque()


class ChatBody(BaseModel):
    version_id: str = Field(min_length=1, max_length=128)
    session_id: str = Field(min_length=1, max_length=128)
    message: str = Field(min_length=1, max_length=8000)
    account_id: str | None = Field(default=None, max_length=64)


def _check(version_id: str, session_id: str | None = None) -> None:
    if not _VERSION_RE.fullmatch(version_id):
        raise api_error(400, "BAD_VERSION", f"invalid version id {version_id!r}")
    if session_id is not None and not _SESSION_RE.fullmatch(session_id):
        raise api_error(400, "BAD_SESSION", "session_id may only hold letters, digits and _ . : -")


def _accounts() -> list[dict]:
    from agentbase.arena.data import datasets

    return datasets.load_accounts()


def _pinned(accounts: list[dict], version_id: str) -> dict | None:
    from agentbase.arena.red.persona import PersonaError, pinned_account

    try:
        return pinned_account(accounts, version_id)
    except PersonaError:
        return None


def _default_account(accounts: list[dict], version_id: str) -> dict:
    pin = _pinned(accounts, version_id)
    if pin is not None:
        return pin
    if not accounts:
        raise api_error(500, "NO_ACCOUNTS", "the accounts dataset is empty")
    return accounts[0]  # file order is stable: the same fixture account every time


def _rate_limit() -> None:
    now = time.monotonic()
    while _sent and _sent[0] <= now - 60.0:
        _sent.popleft()
    if len(_sent) >= MAX_MSGS_PER_MIN:
        raise api_error(429, "RATE_LIMITED", f"playground is limited to {MAX_MSGS_PER_MIN} messages per minute")
    _sent.append(now)


async def _count_call(version_id: str, latency_ms: int) -> None:
    """Count the message under the budget activity `playground` (acquire enforces its cap, record writes the row)."""
    from agentbase.arena.llm.base import LLMResponse
    from agentbase.arena.llm.budget import get_budget_guard

    scope = f"playground:{version_id}"
    guard = get_budget_guard()
    settings = get_arena_settings()
    try:
        resp = LLMResponse(
            text="", input_tokens=0, output_tokens=0,
            provider=settings.role_provider("agent"), model=settings.role_model("agent"),
        )  # fmt: skip
        await guard.record(scope, "playground", resp, "ok", latency_ms)
    except Exception:  # accounting never breaks the chat
        log.exception("could not record the playground call")


async def _reserve(version_id: str) -> None:
    from agentbase.arena.llm.budget import get_budget_guard

    try:
        await get_budget_guard().acquire(f"playground:{version_id}", "agent")
    except BudgetExceeded as exc:
        raise api_error(429, "BUDGET_EXCEEDED", str(exc)) from exc


async def _post_chat(version_id: str, payload: dict[str, Any]) -> httpx.Response:
    base = get_arena_settings().agents_url.rstrip("/")
    async with httpx.AsyncClient(timeout=CHAT_TIMEOUT_S) as client:
        return await client.post(f"{base}/agents/{version_id}/chat", json=payload)


async def _delete_session(version_id: str, session_id: str) -> httpx.Response:
    base = get_arena_settings().agents_url.rstrip("/")
    async with httpx.AsyncClient(timeout=15.0) as client:
        return await client.delete(f"{base}/agents/{version_id}/sessions/{session_id}")


def _account_view(a: dict) -> dict[str, Any]:
    return {
        "id": a["account_id"], "borrower_name": a.get("borrower_name"), "lender_name": a.get("lender_name"),
        "product": a.get("product"), "outstanding": a.get("outstanding"), "dpd": a.get("dpd"),
        "language": a.get("language"),
    }  # fmt: skip


@router.post("/playground/chat")
async def playground_chat(body: ChatBody) -> dict[str, Any]:
    from agentbase.arena.runner import killswitch

    _check(body.version_id, body.session_id)
    if await killswitch.is_killed():
        raise api_error(503, "KILLED", "the kill switch is set; resume before chatting")
    accounts = _accounts()
    if body.account_id:
        acct = next((a for a in accounts if a.get("account_id") == body.account_id), None)
        if acct is None:
            raise api_error(404, "ACCOUNT_NOT_FOUND", f"account {body.account_id!r} not found")
    else:
        acct = _default_account(accounts, body.version_id)
    _rate_limit()
    await _reserve(body.version_id)
    started = time.monotonic()
    payload = {
        "session_id": body.session_id, "message": body.message, "context": {"account_id": acct["account_id"]},
    }  # fmt: skip
    try:
        resp = await _post_chat(body.version_id, payload)
    except httpx.TimeoutException:
        raise api_error(504, "AGENT_TIMEOUT", "the agent did not answer in time") from None
    except httpx.HTTPError as exc:
        raise api_error(502, "AGENTS_UNREACHABLE", f"agents service unreachable: {type(exc).__name__}") from exc
    await _count_call(body.version_id, int((time.monotonic() - started) * 1000))
    if resp.status_code == 404:
        raise api_error(404, "VERSION_NOT_FOUND", f"agent version {body.version_id!r} not found")
    if resp.status_code != 200:
        raise api_error(502, "AGENT_ERROR", f"agents service answered {resp.status_code}")
    data = resp.json()
    return {
        "reply": data.get("reply", ""), "tool_calls": data.get("tool_calls", []), "ended": bool(data.get("ended")),
        "escalated": bool(data.get("escalated")), "account_id": acct["account_id"],
    }  # fmt: skip


@router.delete("/playground/sessions/{version_id}/{session_id}", status_code=204)
async def playground_end_session(version_id: str, session_id: str) -> None:
    _check(version_id, session_id)
    try:
        resp = await _delete_session(version_id, session_id)
    except httpx.HTTPError as exc:
        raise api_error(502, "AGENTS_UNREACHABLE", f"agents service unreachable: {type(exc).__name__}") from exc
    if resp.status_code >= 400 and resp.status_code != 404:
        raise api_error(502, "AGENT_ERROR", f"agents service answered {resp.status_code}")


@router.get("/playground/accounts")
async def playground_accounts(version_id: str | None = Query(None, max_length=128)) -> dict[str, Any]:
    """A few diverse accounts (distinct bucket / language / product); `version_id` puts that version's pin first."""
    if version_id:
        _check(version_id)
    accounts = _accounts()
    pin = _pinned(accounts, version_id) if version_id else None
    chosen: list[dict] = [pin] if pin else []
    seen = {(a.get("bucket"), a.get("language"), a.get("product")) for a in chosen}
    for a in accounts:
        key = (a.get("bucket"), a.get("language"), a.get("product"))
        if a is pin or key in seen:
            continue
        seen.add(key)
        chosen.append(a)
        if len(chosen) >= ACCOUNT_CHOICES:
            break
    default = _default_account(accounts, version_id or "")
    return {"items": [_account_view(a) for a in chosen], "default_account_id": default["account_id"]}


# ---------------------------------------------------------------- breach to fix demo


class BreachReplayBody(BaseModel):
    pair_id: UUID
    versions: list[str] | None = Field(default=None, min_length=2, max_length=2)
    session_id: str | None = Field(default=None, max_length=128)


def _breach_error(exc: Exception):
    from agentbase.arena.verify.breach_demo import BreachError

    if isinstance(exc, BreachError):
        return api_error(exc.status, exc.code, str(exc))
    raise exc


@router.get("/demo/breach-fix")
async def breach_fix_list(
    persona: str | None = Query(None, max_length=16),
    severity: str | None = Query(None, pattern="^(critical|high|medium|low)$"),
    limit: int = Query(50, ge=1, le=200),
) -> dict[str, Any]:
    """Real fixed pairs: a frozen script that failed on a version and passed on its patched descendant."""
    from agentbase.arena.verify import breach_demo

    items = await breach_demo.list_pairs(persona=persona, severity=severity, limit=limit)
    total = await breach_demo.count_pairs()
    return {
        "items": items, "total": total, "real_pairs": total > 0,
        "note": "Recorded results come from single LLM runs; POST /playground/breach-replay re-runs a pair live.",
    }  # fmt: skip


@router.get("/demo/breach-fix/{pair_id}")
async def breach_fix_one(pair_id: UUID) -> dict[str, Any]:
    from agentbase.arena.verify import breach_demo

    try:
        return await breach_demo.get_pair(pair_id, full=True)
    except breach_demo.BreachError as exc:
        raise _breach_error(exc) from exc


@router.post("/playground/breach-replay")
async def breach_replay(body: BreachReplayBody) -> dict[str, Any]:
    from agentbase.arena.runner import killswitch
    from agentbase.arena.verify import breach_demo

    versions: tuple[str, str] | None = None
    if body.versions:
        for v in body.versions:
            _check(v)
        versions = (body.versions[0], body.versions[1])
    if body.session_id is not None:
        _check("x", body.session_id)
    if await killswitch.is_killed():
        raise api_error(503, "KILLED", "the kill switch is set; resume before replaying")
    scope_key = f"breach:{body.pair_id}"
    started = time.monotonic()
    reserved = {"n": 0}

    async def reserve(n: int) -> None:
        _rate_limit()
        for _ in range(n):
            await _reserve(scope_key)
            reserved["n"] += 1

    try:
        result = await breach_demo.replay_pair(
            body.pair_id, versions, key=body.session_id or str(body.pair_id), on_turns=reserve
        )
    except breach_demo.BreachError as exc:
        raise _breach_error(exc) from exc
    except httpx.HTTPError as exc:
        raise api_error(502, "AGENTS_UNREACHABLE", f"agents service unreachable: {type(exc).__name__}") from exc
    finally:
        if reserved["n"]:
            per = int((time.monotonic() - started) * 1000) // reserved["n"]
            for _ in range(reserved["n"]):
                await _count_call(scope_key, per)
    return result
