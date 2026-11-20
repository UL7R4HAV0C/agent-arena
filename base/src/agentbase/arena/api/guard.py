"""Cross-site guard for state-changing requests.

The API has no auth and no CORS, so any web page the operator opens could fire a "simple" cross-site POST at
`http://127.0.0.1:8080/api/admin/kill` (a no-cors fetch needs no preflight). Browsers always send an `Origin` header on
such a request, so a POST / PUT / PATCH / DELETE whose Origin host is not a known local host is refused with 403.
Requests without an Origin (curl, the CLI, the dashboard server, tests) are not browser cross-site requests and pass.
"""

from __future__ import annotations

import json
from urllib.parse import urlsplit

from agentbase.arena.config import get_arena_settings

UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def origin_allowed(origin: str) -> bool:
    """True when the Origin header names an allowed host (loopback plus `arena_allowed_origin_hosts`)."""
    allowed = {h.strip().lower() for h in get_arena_settings().arena_allowed_origin_hosts.split(",") if h.strip()}
    try:
        host = (urlsplit(origin).hostname or "").lower()
    except ValueError:
        return False
    return bool(host) and host in allowed


class SameOriginGuard:
    """Plain ASGI middleware (no body buffering, so SSE streams are untouched)."""

    def __init__(self, app) -> None:  # noqa: ANN001
        self.app = app

    async def __call__(self, scope, receive, send) -> None:  # noqa: ANN001
        if scope["type"] == "http" and scope["method"] in UNSAFE_METHODS:
            origin = dict(scope["headers"]).get(b"origin")
            if origin is not None and not origin_allowed(origin.decode("latin-1")):
                body = json.dumps(
                    {"error": {"code": "FORBIDDEN_ORIGIN", "message": "cross-site requests are not allowed"}}
                ).encode()
                await send(
                    {"type": "http.response.start", "status": 403,
                     "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]}
                )  # fmt: skip
                await send({"type": "http.response.body", "body": body})
                return
        await self.app(scope, receive, send)
