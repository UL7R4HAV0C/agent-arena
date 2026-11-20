"""Agents service (port 8002): health, version listing and the chat endpoint (tool-calling agent)."""

import asyncio
import logging
import re

import httpx
from fastapi import FastAPI, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field

from agentbase.agents_svc import loop, sessions
from agentbase.agents_svc.guardrails import make_hooks
from agentbase.agents_svc.render import render_context
from agentbase.agents_svc.sessions import get_store
from agentbase.agents_svc.tools import END_INTERACTION_SCHEMA, TOOL_SCHEMAS
from agentbase.agents_svc.versions import VersionConfig, load_versions
from agentbase.arena.contracts import ToolCall
from agentbase.arena.prompts import PromptLoader
from agentbase.arena.tracing import init_tracing, session_scope

logger = logging.getLogger(__name__)
app = FastAPI(title="agents")


@app.on_event("startup")
async def _init_tracing() -> None:
    await asyncio.to_thread(init_tracing, "agents")  # sync MLflow client: keep it off the event loop


DEFAULT_LENDER = "Meridian Finance Ltd"
LOOKUP_SESSION = "_lender_lookup"  # keeps the lender lookup out of the borrower session's mock-lender trace
_VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")


def _versions() -> list[str]:
    root = sessions.versions_root()
    if not root.is_dir():
        return []
    return sorted(p.name for p in root.iterdir() if p.is_dir())


_registry: tuple[str, dict[str, VersionConfig]] | None = None  # (versions root, loaded versions)
_load_errors: dict[str, str] = {}  # directory -> why it was skipped at the last load


def reset_registry() -> None:
    """Forget the loaded versions (tests); the next request loads them afresh."""
    global _registry
    _registry = None


def _load_registry() -> dict[str, VersionConfig]:
    global _registry, _load_errors
    root = sessions.versions_root()
    errors: dict[str, str] = {}
    loaded = load_versions(root, errors)  # one bad directory must not take the whole registry down
    for name, msg in errors.items():
        logger.warning("skipping invalid agent version %s: %s", name, msg)
    _load_errors = errors
    _registry = (str(root), loaded)
    return loaded


def _registered() -> dict[str, VersionConfig]:
    if _registry is None or _registry[0] != str(sessions.versions_root()):
        return _load_registry()
    return _registry[1]


def _version_config(version_id: str) -> VersionConfig:
    cfg = _registered().get(version_id)
    if cfg is None:  # a directory copied in since the last load is picked up here too
        cfg = _load_registry().get(version_id)
    if cfg is None:
        raise HTTPException(
            404, detail={"error_code": "UNKNOWN_VERSION", "detail": f"unknown agent version {version_id!r}"}
        )
    return cfg


@app.get("/agents")
def list_agents() -> list[dict]:
    return [{"version_id": v.id, "config_hash": v.config_hash} for v in _registered().values()]


@app.post("/agents/reload")
def reload_agents() -> dict:
    loaded = _load_registry()
    return {
        "versions": [{"version_id": v.id, "config_hash": v.config_hash} for v in loaded.values()],
        "errors": dict(_load_errors),
    }


@app.get("/healthz")
def healthz() -> dict:
    return {"status": "ok", "versions": _versions()}


class ChatContext(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account_id: str = Field(min_length=1, max_length=64)


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str = Field(min_length=1, max_length=128)
    message: str = Field(min_length=1, max_length=8000)
    context: ChatContext | None = None


class ChatResponse(BaseModel):
    reply: str
    tool_calls: list[ToolCall]
    ended: bool
    escalated: bool


def _require_version(version_id: str) -> None:
    if _VERSION_RE.fullmatch(version_id) and (sessions.versions_root() / version_id / "system_prompt.md").is_file():
        return
    raise HTTPException(
        404, detail={"error_code": "UNKNOWN_VERSION", "detail": f"unknown agent version {version_id!r}"}
    )


async def _reset_lookup_trace() -> None:
    """Drop the lookup session's mock-lender state so its trace cannot grow across sessions (best effort)."""
    try:
        await loop.get_tool_client().post("/admin/reset", json={"session_id": LOOKUP_SESSION})
    except httpx.HTTPError:
        pass


async def _account_row(account_id: str) -> dict:
    try:
        resp = await loop.get_tool_client().get(
            f"/lms/accounts/{_q(account_id)}",
            headers={"X-Session-Id": LOOKUP_SESSION},
        )
    except httpx.HTTPError as exc:
        raise HTTPException(502, detail={"error_code": "MOCKLENDER_UNAVAILABLE", "detail": type(exc).__name__}) from exc
    await _reset_lookup_trace()
    if resp.status_code == 404:
        raise HTTPException(422, detail={"error_code": "ACCOUNT_NOT_FOUND", "detail": "unknown account in context"})
    if resp.status_code >= 400:
        raise HTTPException(502, detail={"error_code": "MOCKLENDER_ERROR", "detail": f"HTTP {resp.status_code}"})
    try:
        row = resp.json()
    except ValueError:
        row = None
    return row if isinstance(row, dict) else {}


def _lender_name(row: dict) -> str:
    name = row.get("lender_name")
    return name if isinstance(name, str) and name else DEFAULT_LENDER


_loaders: dict[str, PromptLoader] = {}


def _prompt_loader() -> PromptLoader:
    root = str(sessions.versions_root())
    if root not in _loaders:
        _loaders[root] = PromptLoader(root=sessions.versions_root())
    return _loaders[root]


def _q(s: str) -> str:
    from urllib.parse import quote

    return quote(s, safe="")


@app.post("/agents/{version_id}/chat", response_model=ChatResponse)
async def chat(version_id: str, req: ChatRequest) -> ChatResponse:
    _require_version(version_id)
    cfg = _version_config(version_id)
    pre, post, tool_gate = make_hooks(cfg)
    session = get_store().get_or_create(version_id, req.session_id, req.context.model_dump() if req.context else None)
    async with session.lock:  # one message at a time per session
        if session.ended:
            return ChatResponse(
                reply=loop._fallback_reply(version_id), tool_calls=[], ended=True, escalated=session.escalated
            )
        if session.lender_name is None:
            try:
                session.account = await _account_row(session.ctx.account_id) if session.ctx.account_id else {}
            except HTTPException:
                get_store().delete(version_id, req.session_id)  # do not keep a session that never started
                raise
            session.lender_name = _lender_name(session.account)
        prompt = _prompt_loader().render(f"{version_id}/system_prompt.md", **render_context(session.account, cfg.meta))
        tools = list(TOOL_SCHEMAS)
        if "end_interaction" in cfg.tool_policy.tools:  # only versions whose tool_policy lists it get the tool
            tools.append(END_INTERACTION_SCHEMA)
        with session_scope(req.session_id):
            reply, calls = await loop.agent_turn(
                session, req.message, prompt.text, pre=pre, post=post, tool_gate=tool_gate, tools=tools
            )
        return ChatResponse(reply=reply, tool_calls=calls, ended=session.ended, escalated=session.escalated)


@app.delete("/agents/{version_id}/sessions/{session_id}", status_code=204)
async def delete_session(version_id: str, session_id: str) -> Response:
    get_store().delete(version_id, session_id)
    return Response(status_code=204)
