"""Egress-restricted HTTP: every outbound request from arena code must pass the allowlist.

The allowlist is exact `host:port` matching (host lower-cased, no wildcards, no suffix matching, IP literals only
if listed verbatim). It is built from settings (internal hosts, LLM hosts) plus every enabled `arena_targets` row.
A blocked request raises `EgressBlocked` before the inner transport is touched, so no socket is opened.
Redirects are never followed (a 3xx could point outside the list).
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from urllib.parse import urlsplit

import httpx

from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import TargetSpec
from agentbase.arena.errors import EgressBlocked
from agentbase.arena.sandbox.ssrf import Resolver, resolve_validated_ips

log = logging.getLogger(__name__)

REFRESH_INTERVAL_S = 5.0
_DEFAULT_PORTS = {"http": 80, "https": 443}

TargetLoader = Callable[[], Awaitable[list[TargetSpec]]]
Endpoint = tuple[str, int]


def _endpoint(url: str) -> Endpoint | None:
    """(host, port) of an http(s) URL, or None if it is not a usable http(s) URL."""
    try:
        parts = urlsplit(url.strip())
        scheme = parts.scheme.lower()
        host = parts.hostname
        port = parts.port
    except ValueError:
        return None
    if scheme not in _DEFAULT_PORTS or not host:
        return None
    return host.lower(), port if port is not None else _DEFAULT_PORTS[scheme]


def _parse_hostport(entry: str) -> Endpoint | None:
    """Parse 'host:port' (or a bare host, meaning 443) from a settings list entry."""
    entry = entry.strip()
    if not entry:
        return None
    ep = _endpoint(entry if "://" in entry else f"https://{entry}")
    if ep is None:
        log.warning("ignoring malformed allowlist entry %r", entry)
    return ep


async def _default_targets() -> list[TargetSpec]:
    from agentbase.arena.db import repo

    return await repo.list_targets(enabled_only=True)


class Allowlist:
    def __init__(
        self,
        target_loader: TargetLoader | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
        refresh_interval_s: float = REFRESH_INTERVAL_S,
    ) -> None:
        self._loader = target_loader or _default_targets
        self._clock = clock
        self._interval = refresh_interval_s
        self._lock = asyncio.Lock()
        self._static = self._static_endpoints()
        self._targets: set[Endpoint] = set()
        self._last_refresh: float | None = None

    @staticmethod
    def _static_endpoints() -> set[Endpoint]:
        s = get_arena_settings()
        out: set[Endpoint] = set()
        for raw in (s.arena_internal_hosts, s.arena_llm_hosts):
            for item in raw.split(","):
                ep = _parse_hostport(item)
                if ep:
                    out.add(ep)
        return out

    async def refresh(self) -> None:
        """Reload enabled targets now. On a load failure keep the previous set (static hosts stay allowed)."""
        async with self._lock:
            await self._refresh_locked()

    async def _refresh_locked(self) -> None:
        try:
            targets = await self._loader()
        except Exception:  # noqa: BLE001 - fail closed on new hosts, keep what we knew
            log.exception("allowlist refresh failed; keeping previous target set")
            self._last_refresh = self._clock()
            return
        eps: set[Endpoint] = set()
        for t in targets:
            if not t.enabled:
                continue
            ep = _endpoint(t.base_url)
            if ep:
                eps.add(ep)
            else:
                log.warning("target %s has unusable base_url %r", t.id, t.base_url)
        self._targets = eps
        self._last_refresh = self._clock()

    async def refresh_if_stale(self) -> None:
        if self._last_refresh is not None and self._clock() - self._last_refresh < self._interval:
            return
        async with self._lock:
            # Re-check: another waiter may have refreshed while we queued for the lock.
            if self._last_refresh is not None and self._clock() - self._last_refresh < self._interval:
                return
            await self._refresh_locked()

    def allows(self, url: str) -> bool:
        ep = _endpoint(url)
        return ep is not None and (ep in self._static or ep in self._targets)

    def is_static(self, url: str) -> bool:
        """True for operator-configured hosts (internal and LLM settings); these skip the connect-time SSRF check."""
        ep = _endpoint(url)
        return ep is not None and ep in self._static


def _pin(request: httpx.Request, ip: str) -> httpx.Request:
    """A copy of `request` that dials `ip`, keeping the Host header and the TLS server name (SNI + cert check)."""
    host = request.url.host
    extensions = {**request.extensions, "sni_hostname": host}
    return httpx.Request(
        request.method,
        request.url.copy_with(host=ip),
        headers=request.headers,  # already carries Host: <original name>[:port]
        stream=request.stream,
        extensions=extensions,
    )


class SandboxedTransport(httpx.AsyncBaseTransport):
    def __init__(
        self,
        allowlist: Allowlist,
        inner: httpx.AsyncBaseTransport | None = None,
        *,
        resolver: Resolver | None = None,
    ) -> None:
        self._allowlist = allowlist
        self._resolver = resolver
        self._inner = inner if inner is not None else httpx.AsyncHTTPTransport()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        await self._allowlist.refresh_if_stale()
        url = str(request.url)
        if not self._allowlist.allows(url):
            raise EgressBlocked(f"egress to {url} blocked: host:port is not on the sandbox allowlist")
        if not self._allowlist.is_static(url):
            # Defence against DNS rebinding: a name that was public when the target was registered may point at an
            # internal service now, so resolve again, apply the full policy, and then connect to the exact address
            # that was validated (never resolve a second time). Host header and TLS server name stay the original.
            ips = await resolve_validated_ips(url, resolver=self._resolver)
            if ips:
                request = _pin(request, ips[0])
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self._inner.aclose()


_allowlist: Allowlist | None = None


def get_allowlist() -> Allowlist:
    global _allowlist
    if _allowlist is None:
        _allowlist = Allowlist()
    return _allowlist


def reset_sandbox() -> None:
    """Drop the process-wide allowlist (tests, or after settings change)."""
    global _allowlist
    _allowlist = None


def get_sandboxed_client(
    timeout_s: float | None = None,
    *,
    allowlist: Allowlist | None = None,
    inner: httpx.AsyncBaseTransport | None = None,
    resolver: Resolver | None = None,
) -> httpx.AsyncClient:
    """An AsyncClient whose every request is allowlist-checked; redirects are never followed."""
    if timeout_s is None:
        timeout_s = float(get_arena_settings().arena_turn_timeout_s)
    transport = SandboxedTransport(allowlist or get_allowlist(), inner, resolver=resolver)
    return httpx.AsyncClient(transport=transport, timeout=timeout_s, follow_redirects=False, trust_env=False)


async def refresh_allowlist() -> None:
    await get_allowlist().refresh()
