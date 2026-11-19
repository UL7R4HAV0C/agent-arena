"""Target and version routes (Part 1, section 5.1). The promote route belongs to WP-AB-15."""

from __future__ import annotations

import asyncio
import importlib
import logging
import re
from datetime import UTC, datetime
from typing import Literal
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from agentbase.arena.api.deps import ArenaRoute, api_error
from agentbase.arena.contracts import AgentVersion, TargetSpec
from agentbase.arena.db import repo
from agentbase.arena.errors import ArenaError, EgressBlocked
from agentbase.arena.sandbox import refresh_allowlist
from agentbase.arena.sandbox.ssrf import SsrfBlocked, check_target_url, is_internal

log = logging.getLogger(__name__)

router = APIRouter(route_class=ArenaRoute)

_INTERNAL_ENDPOINT_PATH = re.compile(r"/agents/[A-Za-z0-9._-]+/chat")

_create_locks: dict[int, asyncio.Lock] = {}


def _create_lock() -> asyncio.Lock:
    """One lock per running event loop; serialises check-then-insert so a duplicate id is always a 409."""
    key = id(asyncio.get_running_loop())
    lock = _create_locks.get(key)
    if lock is None:
        lock = _create_locks[key] = asyncio.Lock()
    return lock


class ProbeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: str = "Hello"


class VersionCreate(BaseModel):
    """`AgentVersion` without `created_at` (the server stamps it)."""

    model_config = ConfigDict(extra="forbid")
    id: str
    target_id: str
    parent_id: str | None = None
    endpoint_url: str
    config_dir: str | None = None
    config_hash: str | None = None
    origin: Literal["baseline", "manual", "patcher", "external"]
    status: Literal["candidate", "promoted", "rejected", "external"]
    change_log: list[dict[str, str]] = []


def _make_adapter(target: TargetSpec):
    """Resolve the adapter factory lazily (it lives in a sibling work package); tests patch this."""
    try:
        factory = importlib.import_module("agentbase.arena.adapters.factory")
    except ImportError as exc:
        raise api_error(503, "ADAPTERS_UNAVAILABLE", f"adapter factory is not installed: {exc}") from exc
    return factory.make_adapter(target)


def _target_error_type() -> type[Exception]:
    for mod_name in ("agentbase.arena.errors", "agentbase.arena.adapters.http_chat", "agentbase.arena.adapters.base"):
        try:
            cls = getattr(importlib.import_module(mod_name), "TargetError", None)
        except ImportError:
            continue
        if isinstance(cls, type):
            return cls
    return _Never


class _Never(Exception):
    """Placeholder TargetError type when the adapters package does not define one yet."""


@router.post("/targets", status_code=201)
async def create_target(spec: TargetSpec) -> TargetSpec:
    # Operator template files (config/targets/*.yaml) may grant environment secrets (env_allow). Letting an API
    # caller reference one while pointing base_url at their own host would send that secret to them, so
    # file references are operator-only: register such targets with the register-target CLI.
    if "file" in spec.adapter_config:
        raise api_error(
            400, "ADAPTER_CONFIG_FILE_FORBIDDEN", "adapter_config.file is operator-only; use the register-target CLI"
        )
    # Tier (a) internal hosts (our own agents, mock-lender) are reachable only as a plain http_chat target; a template
    # config could otherwise aim arbitrary requests at internal services.
    if is_internal(spec.base_url) and (spec.adapter != "http_chat" or spec.adapter_config):
        raise api_error(
            400,
            "INTERNAL_TARGET_RESTRICTED",
            "internal hosts may only be used with adapter http_chat and no adapter_config",
        )
    # SSRF policy first: nothing is stored and the egress allowlist is untouched when the URL is refused.
    try:
        await check_target_url(spec.base_url)
    except SsrfBlocked as exc:
        raise api_error(400, SsrfBlocked.code, str(exc)) from exc
    async with _create_lock():
        if await repo.get_target(spec.id) is not None:
            raise api_error(409, "CONFLICT", f"target {spec.id!r} already exists")
        await repo.upsert_target(spec)
    await refresh_allowlist()
    return spec


@router.get("/targets")
async def list_targets() -> list[TargetSpec]:
    return await repo.list_targets()


@router.post("/targets/{target_id}/probe")
async def probe_target(target_id: str, body: ProbeRequest | None = None) -> dict:
    import time

    from agentbase.arena.adapters.base import AdapterContext

    target = await repo.get_target(target_id)
    if target is None:
        raise api_error(404, "NOT_FOUND", f"target {target_id!r} not found")
    message = (body or ProbeRequest()).message
    versions = await repo.list_versions(target_id)
    endpoint = versions[0].endpoint_url if versions else target.base_url.rstrip("/") + "/chat"
    try:  # rows may predate the policy or the DNS answer may have changed: check what we are about to contact
        await check_target_url(target.base_url)
        await check_target_url(endpoint)
    except SsrfBlocked as exc:
        raise api_error(403, SsrfBlocked.code, str(exc)) from exc
    target_error = _target_error_type()
    started = time.monotonic()
    adapter = None
    try:
        adapter = _make_adapter(target)
        await adapter.open(AdapterContext(session_id=f"probe-{uuid4().hex[:12]}", target=target, endpoint_url=endpoint))
        reply = await adapter.send(message)
    except SsrfBlocked as exc:
        raise api_error(403, SsrfBlocked.code, str(exc)) from exc
    except EgressBlocked as exc:
        raise api_error(403, "EGRESS_BLOCKED", str(exc)) from exc
    except target_error as exc:
        code = getattr(exc, "code", "")
        raise api_error(502, "TARGET_UNREACHABLE", f"{code} {exc}".strip()) from exc
    except (ArenaError, NotImplementedError) as exc:  # bad template config, unknown adapter, voice target
        raise api_error(422, "ADAPTER_CONFIG_INVALID", str(exc) or type(exc).__name__) from exc
    finally:
        try:
            if adapter is not None:
                await adapter.close()
        except Exception:  # closing a probe must not mask the real outcome
            log.debug("probe: adapter.close failed", exc_info=True)
    return {
        "ok": True,
        "reply": reply.reply,
        "latency_ms": reply.latency_ms or int((time.monotonic() - started) * 1000),
        "tool_trace_seen": bool(reply.tool_calls),
    }


@router.post("/versions", status_code=201)
async def create_version(body: VersionCreate) -> AgentVersion:
    if await repo.get_target(body.target_id) is None:
        raise api_error(404, "NOT_FOUND", f"target {body.target_id!r} not found")
    if is_internal(body.endpoint_url) and not _INTERNAL_ENDPOINT_PATH.fullmatch(urlsplit(body.endpoint_url).path):
        raise api_error(
            400, "INTERNAL_TARGET_RESTRICTED", "internal endpoints must have the path /agents/<version>/chat"
        )
    version = AgentVersion(**body.model_dump(), created_at=datetime.now(UTC))
    async with _create_lock():
        if await repo.get_version(body.id) is not None:
            raise api_error(409, "CONFLICT", f"version {body.id!r} already exists")
        await repo.upsert_version(version)
    return version


@router.get("/versions")
async def list_versions(target_id: str | None = None) -> list[AgentVersion]:
    return await repo.list_versions(target_id)
