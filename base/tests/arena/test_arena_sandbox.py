"""Sandbox allowlist and transport. No network, no DB: targets come from an injected loader."""

import asyncio
import functools

import httpx
import pytest

from agentbase.arena.contracts import TargetSpec
from agentbase.arena.errors import EgressBlocked
from agentbase.arena.sandbox import transport as tr
from agentbase.arena.sandbox.transport import Allowlist, get_sandboxed_client


def run_async(fn):
    @functools.wraps(fn)
    def wrapper(*a, **kw):
        return asyncio.run(fn(*a, **kw))

    return wrapper


def _t(id_: str, base_url: str, enabled: bool = True) -> TargetSpec:
    return TargetSpec(id=id_, name=id_, owner="o", base_url=base_url, enabled=enabled)


class Box:
    """Mutable target list + inner MockTransport that records calls."""

    def __init__(self, targets=()):
        self.targets = list(targets)
        self.loads = 0
        self.calls: list[str] = []
        self.now = 1000.0

    async def loader(self):
        self.loads += 1
        return list(self.targets)

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(str(request.url))
        if request.url.path == "/redir":
            return httpx.Response(302, headers={"location": "http://evil.example/x"})
        return httpx.Response(200, json={"ok": True})

    def client(self):
        al = Allowlist(self.loader, clock=lambda: self.now)
        return get_sandboxed_client(5, allowlist=al, inner=httpx.MockTransport(self.handler)), al


@run_async
async def test_unregistered_host_raises_egress_blocked():
    box = Box()
    c, _ = box.client()
    with pytest.raises(EgressBlocked):
        await c.get("http://evil.example/steal")
    assert box.calls == []  # inner transport never called


@run_async
async def test_registered_target_allowed():
    box = Box([_t("partner-07", "https://Partner07.Example.com")])
    c, al = box.client()
    r = await c.get("https://partner07.example.com/chat")  # case-insensitive, default port 443
    assert r.status_code == 200
    # same host on the wrong default port / scheme is a different endpoint
    with pytest.raises(EgressBlocked):
        await c.get("http://partner07.example.com/chat")  # port 80
    with pytest.raises(EgressBlocked):
        await c.get("https://partner07.example.com:8443/chat")
    assert not al.allows("https://sub.partner07.example.com/")  # no suffix matching
    assert not al.allows("https://example.com/")
    assert len(box.calls) == 1


@run_async
async def test_static_hosts_allowed_and_non_http_blocked():
    box = Box()
    _, al = box.client()
    await al.refresh()
    assert al.allows("http://mock-lender:8001/x")
    assert not al.allows("http://mock-lender:9999/x")
    assert al.allows("https://generativelanguage.googleapis.com/v1")
    assert not al.allows("ftp://mock-lender:8001/x")
    assert not al.allows("not a url")


@run_async
async def test_disabled_target_blocked():
    box = Box([_t("a", "http://a.example:9000", enabled=False)])
    c, _ = box.client()
    with pytest.raises(EgressBlocked):
        await c.get("http://a.example:9000/chat")
    assert box.calls == []


@run_async
async def test_redirect_not_followed():
    box = Box([_t("a", "http://a.example:9000")])
    c, _ = box.client()
    r = await c.get("http://a.example:9000/redir")
    assert r.status_code == 302
    assert box.calls == ["http://a.example:9000/redir"]  # evil.example never requested


@run_async
async def test_ip_literal_not_in_list_blocked():
    box = Box([_t("a", "http://10.1.2.3:9000")])
    c, _ = box.client()
    for url in ("http://127.0.0.1:8001/", "http://10.1.2.4:9000/", "http://[::1]:9000/", "http://10.1.2.3:9001/"):
        with pytest.raises(EgressBlocked):
            await c.get(url)
    assert box.calls == []
    assert (await c.get("http://10.1.2.3:9000/ok")).status_code == 200


@run_async
async def test_refresh_throttled_and_picks_up_changes():
    box = Box()
    c, al = box.client()
    with pytest.raises(EgressBlocked):
        await c.get("http://late.example:9000/")
    box.targets.append(_t("late", "http://late.example:9000"))
    box.now += 1  # within 5 s: still cached
    with pytest.raises(EgressBlocked):
        await c.get("http://late.example:9000/")
    assert box.loads == 1
    box.now += 5
    assert (await c.get("http://late.example:9000/")).status_code == 200
    assert box.loads == 2
    box.targets.clear()
    await al.refresh()  # explicit refresh ignores the throttle
    assert not al.allows("http://late.example:9000/")


@run_async
async def test_concurrent_requests_share_one_refresh():
    box = Box([_t("a", "http://a.example:9000")])
    c, _ = box.client()
    rs = await asyncio.gather(*[c.get("http://a.example:9000/") for _ in range(30)])
    assert all(r.status_code == 200 for r in rs)
    assert box.loads == 1


@run_async
async def test_loader_failure_keeps_previous_set():
    box = Box([_t("a", "http://a.example:9000")])
    c, al = box.client()
    await al.refresh()

    async def boom():
        raise RuntimeError("db down")

    al._loader = boom
    box.now += 10
    assert (await c.get("http://a.example:9000/")).status_code == 200
    with pytest.raises(EgressBlocked):
        await c.get("http://b.example:9000/")


@run_async
async def test_default_client_uses_process_allowlist(monkeypatch):
    tr.reset_sandbox()
    box = Box([_t("a", "http://a.example:9000")])
    monkeypatch.setattr(tr, "_default_targets", box.loader)
    try:
        await tr.refresh_allowlist()
        assert tr.get_allowlist().allows("http://a.example:9000/")
        c = get_sandboxed_client()
        assert c.follow_redirects is False
        assert c.timeout.read == 30.0
    finally:
        tr.reset_sandbox()
