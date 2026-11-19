"""Shared API helpers: the uniform error body and the bootstrap that registers our own agents.

Every non-2xx body is `{"error": {"code": "<UPPER_SNAKE>", "message": "<text>"}}` (Part 1, section 5).
`app.py` is frozen, so the shape is produced per router by `ArenaRoute` (use `APIRouter(route_class=ArenaRoute)`)
instead of an app-wide exception handler.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Coroutine
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml
from fastapi import HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import AgentVersion, TargetSpec

log = logging.getLogger(__name__)

OWN_TARGET_ID = "own"
BASELINE_VERSION_ID = "v0"
_BOOTSTRAP_ATTEMPTS = 3
_BOOTSTRAP_RETRY_S = 1.0


def api_error(status: int, code: str, message: str) -> HTTPException:
    """Build the exception to `raise`; `ArenaRoute` renders it as `{"error": {"code", "message"}}`."""
    return HTTPException(status_code=status, detail={"error": {"code": code, "message": message}})


def _error_response(status: int, code: str, message: str, headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status, headers=headers)


def _validation_message(exc: RequestValidationError) -> str:
    parts = []
    for err in exc.errors():
        loc = ".".join(str(p) for p in err.get("loc", ()))
        parts.append(f"{loc}: {err.get('msg', 'invalid')}")
    return "; ".join(parts) or "request validation failed"


_STATUS_CODES = {400: "BAD_REQUEST", 404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED", 409: "CONFLICT", 429: "RATE_LIMITED"}


class ArenaRoute(APIRoute):
    """Route class that turns HTTPException and request-validation errors into the uniform error body."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        original = super().get_route_handler()

        async def handler(request: Request) -> Response:
            try:
                return await original(request)
            except RequestValidationError as exc:
                return _error_response(422, "VALIDATION_ERROR", _validation_message(exc))
            except HTTPException as exc:
                detail = exc.detail
                if isinstance(detail, dict) and "error" in detail:
                    return _error_response(
                        exc.status_code, detail["error"]["code"], detail["error"]["message"], exc.headers
                    )
                code = _STATUS_CODES.get(exc.status_code, "ERROR")
                return _error_response(exc.status_code, code, str(detail), exc.headers)

        return handler


def _read_parent_id(version_id: str) -> str | None:
    """parent_id from agent_versions/<id>/meta.yaml when that directory is readable here, else None."""
    meta = Path(get_arena_settings().arena_agent_versions_dir) / version_id / "meta.yaml"
    try:
        data = yaml.safe_load(meta.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return None
    parent = data.get("parent_id") if isinstance(data, dict) else None
    return str(parent) if parent else None


async def _fetch_agent_list(agents_url: str) -> list[dict[str, Any]]:
    from agentbase.arena.sandbox import get_sandboxed_client

    async with get_sandboxed_client() as client:
        resp = await client.get(f"{agents_url}/agents")
        resp.raise_for_status()
        data = resp.json()
    if not isinstance(data, list):
        raise ValueError(f"GET {agents_url}/agents returned {type(data).__name__}, expected a list")
    return [d for d in data if isinstance(d, dict) and isinstance(d.get("version_id"), str)]


async def startup_bootstrap() -> None:
    """Register target "own" and every version the agents service lists. Idempotent; never raises.

    Existing versions keep their status, origin, parent and change_log (a promoted or patcher version must not be
    reset by a restart); only endpoint, config_dir and config_hash are refreshed.
    """
    from agentbase.arena.db import repo
    from agentbase.arena.sandbox import refresh_allowlist

    agents_url = get_arena_settings().agents_url.rstrip("/")
    try:
        await repo.upsert_target(
            TargetSpec(
                id=OWN_TARGET_ID,
                name="Own collections agent",
                owner="own",
                base_url=agents_url,
                adapter="http_chat",
                exposes_tool_trace=True,
                controllable_env=True,
            )
        )
        await refresh_allowlist()
    except Exception:
        log.exception("bootstrap: could not register target %r", OWN_TARGET_ID)
        return

    agents: list[dict[str, Any]] = []
    for attempt in range(1, _BOOTSTRAP_ATTEMPTS + 1):
        try:
            agents = await _fetch_agent_list(agents_url)
            break
        except Exception as exc:
            log.warning("bootstrap: GET %s/agents failed (attempt %d): %s", agents_url, attempt, exc)
            if attempt < _BOOTSTRAP_ATTEMPTS:
                await asyncio.sleep(_BOOTSTRAP_RETRY_S)
    else:
        return

    for item in agents:
        vid = item["version_id"]
        try:
            existing = await repo.get_version(vid)
            endpoint = f"{agents_url}/agents/{vid}/chat"
            config_hash = item.get("config_hash")
            if existing is not None:
                version = existing.model_copy(
                    update={"endpoint_url": endpoint, "config_dir": f"agent_versions/{vid}", "config_hash": config_hash}
                )
            else:
                is_base = vid == BASELINE_VERSION_ID
                version = AgentVersion(
                    id=vid,
                    target_id=OWN_TARGET_ID,
                    parent_id=_read_parent_id(vid),
                    endpoint_url=endpoint,
                    config_dir=f"agent_versions/{vid}",
                    config_hash=config_hash,
                    origin="baseline" if is_base else "manual",
                    status="promoted" if is_base else "candidate",
                    created_at=datetime.now(UTC),
                )
            await repo.upsert_version(version)
        except Exception:
            log.exception("bootstrap: could not register version %r", vid)
