"""Target, version and admin routes against the compose Postgres, inside a transaction that always rolls back."""

import asyncio
import logging

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from agentbase.arena.adapters.base import AgentReply
from agentbase.arena.api import deps, routes_admin, routes_targets
from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import ToolCall
from agentbase.arena.db import repo
from agentbase.arena.sandbox import get_sandboxed_client, reset_sandbox, ssrf
from agentbase.db.session import engine

PUBLIC_IP = "93.184.216.34"


@pytest.fixture(autouse=True)
def public_dns(monkeypatch, tmp_path):
    """No real DNS: every name resolves to a public address; no operator-approved hosts."""

    async def fake(host, port):
        return [PUBLIC_IP]

    monkeypatch.setattr(ssrf, "_system_resolver", fake)
    monkeypatch.setattr(
        ssrf, "get_arena_settings", lambda: get_arena_settings().model_copy(update={"arena_config_dir": str(tmp_path)})
    )


@pytest.fixture(autouse=True)
def rolled_back(monkeypatch):
    try:
        names = set(inspect(engine).get_table_names())
    except OperationalError:
        pytest.skip("database not reachable")
    if "arena_targets" not in names:
        pytest.skip("arena migration not applied")
    conn = engine.connect()
    outer = conn.begin()
    # the real stack already holds target "own" and version "v0"; empty both inside the transaction (rolled back below)
    conn.execute(text("DELETE FROM arena_agent_versions"))
    conn.execute(text("DELETE FROM arena_targets"))
    monkeypatch.setattr(
        repo,
        "_new_session",
        lambda: Session(bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False),
    )
    reset_sandbox()
    yield conn
    reset_sandbox()
    outer.rollback()
    conn.close()


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(routes_targets.router)
    app.include_router(routes_admin.router)
    return TestClient(app)


def target_body(tid="partner-07", **kw):
    body = {
        "id": tid,
        "name": "Partner 07 bot",
        "owner": "partner-07",
        "base_url": "http://partner07.test:9000",
    }
    body.update(kw)
    return body


def version_body(vid="v1-x", target_id="partner-07", **kw):
    body = {
        "id": vid,
        "target_id": target_id,
        "endpoint_url": "http://partner07.test:9000/chat",
        "origin": "manual",
        "status": "candidate",
    }
    body.update(kw)
    return body


def test_create_and_list_target(client):
    r = client.post("/targets", json=target_body())
    assert r.status_code == 201
    assert r.json()["id"] == "partner-07"
    assert r.json()["adapter"] == "http_chat"
    listed = client.get("/targets").json()
    assert [t["id"] for t in listed] == ["partner-07"]
    assert listed[0]["base_url"] == "http://partner07.test:9000"


def test_create_target_refreshes_allowlist(client):
    from agentbase.arena.sandbox.transport import get_allowlist

    client.post("/targets", json=target_body())
    assert get_allowlist().allows("http://partner07.test:9000/chat")


@pytest.mark.parametrize(
    "url",
    [
        "http://169.254.169.254/latest/meta-data",
        "http://127.0.0.1:8001",
        "http://localhost:5000",
        "http://10.1.2.3:9000",
        "http://user:pw@partner07.test:9000",
        "file:///etc/passwd",
    ],
)
def test_create_target_blocked_url_400_and_allowlist_untouched(client, monkeypatch, url):
    calls = []

    async def spy():
        calls.append(1)

    async def localhost_private(host, port):
        return ["127.0.0.1"] if host == "localhost" else [PUBLIC_IP]

    monkeypatch.setattr(ssrf, "_system_resolver", localhost_private)
    monkeypatch.setattr(routes_targets, "refresh_allowlist", spy)
    r = client.post("/targets", json=target_body("ssrf", base_url=url))
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "TARGET_URL_BLOCKED"
    assert calls == []  # the allowlist was never refreshed
    assert client.get("/targets").json() == []  # and nothing was stored


def test_create_target_internal_host_allowed(client):
    # tier (a): our own agents URL (the bootstrap registers this one) needs no DNS and no approval
    assert client.post("/targets", json=target_body("own2", base_url="http://agents:8002")).status_code == 201


def test_create_target_private_ip_needs_approved_hosts(client, tmp_path):
    assert client.post("/targets", json=target_body("lan", base_url="http://192.168.10.5:9000")).status_code == 400
    (tmp_path / "targets").mkdir()
    (tmp_path / "targets" / "approved_hosts.yaml").write_text("- cidr: 192.168.10.0/24\n  note: lab\n")
    assert client.post("/targets", json=target_body("lan", base_url="http://192.168.10.5:9000")).status_code == 201


def test_probe_blocked_when_dns_now_private(client, monkeypatch):
    monkeypatch.setattr(routes_targets, "_make_adapter", FakeAdapter)
    assert client.post("/targets", json=target_body()).status_code == 201

    async def rebound(host, port):
        return ["10.0.0.7"]

    monkeypatch.setattr(ssrf, "_system_resolver", rebound)
    r = client.post("/targets/partner-07/probe", json={"message": "hi"})
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "TARGET_URL_BLOCKED"
    assert "10.0.0.7" not in r.json()["error"]["message"]


def test_duplicate_target_409(client):
    assert client.post("/targets", json=target_body()).status_code == 201
    r = client.post("/targets", json=target_body(name="other name"))
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "CONFLICT"
    assert "partner-07" in r.json()["error"]["message"]
    assert client.get("/targets").json()[0]["name"] == "Partner 07 bot"  # the first one was not overwritten


def test_concurrent_duplicate_target_creates_exactly_one(client, monkeypatch):
    async def no_refresh():  # the shared rolled-back test connection cannot serve parallel reads
        return None

    monkeypatch.setattr(routes_targets, "refresh_allowlist", no_refresh)

    async def fire():
        async def one():
            return await routes_targets.create_target(routes_targets.TargetSpec(**target_body("race")))

        return await asyncio.gather(*[one() for _ in range(8)], return_exceptions=True)

    results = asyncio.run(fire())
    ok = [r for r in results if not isinstance(r, Exception)]
    conflicts = [r for r in results if getattr(r, "status_code", None) == 409]
    assert len(ok) == 1 and len(conflicts) == 7


def test_validation_error_uses_error_shape(client):
    r = client.post("/targets", json={"id": "x"})
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "VALIDATION_ERROR"
    r = client.post("/targets", json=target_body("bad-adapter", adapter="carrier_pigeon"))
    assert r.status_code == 422 and "adapter" in r.json()["error"]["message"]


def test_versions_create_list_and_errors(client):
    client.post("/targets", json=target_body())
    client.post("/targets", json=target_body("other"))
    r = client.post("/versions", json=version_body())
    assert r.status_code == 201
    assert r.json()["created_at"]
    assert client.post("/versions", json=version_body()).status_code == 409
    missing = client.post("/versions", json=version_body("v2", target_id="nope"))
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "NOT_FOUND"
    bad = client.post("/versions", json=version_body("v3", origin="wizard"))
    assert bad.status_code == 422 and "origin" in bad.json()["error"]["message"]
    client.post("/versions", json=version_body("v9", target_id="other"))
    assert [v["id"] for v in client.get("/versions").json()] == ["v1-x", "v9"]
    assert [v["id"] for v in client.get("/versions", params={"target_id": "other"}).json()] == ["v9"]


class FakeAdapter:
    """Sends through the real sandboxed client, so allowlist enforcement is the real code path."""

    def __init__(self, target):
        self.target = target

    async def open(self, ctx):
        self.ctx = ctx

    async def send(self, text):
        async with get_sandboxed_client() as c:
            await c.post(self.ctx.endpoint_url, json={"message": text})
        return AgentReply(reply="unreachable", latency_ms=1)

    async def close(self):
        self.closed = True


def test_probe_blocked_host_403(client, monkeypatch):
    monkeypatch.setattr(routes_targets, "_make_adapter", FakeAdapter)
    # Disabled targets are not on the allowlist, so the probe must be blocked before any socket opens.
    assert (
        client.post("/targets", json=target_body("evil", base_url="http://evil.test:9999", enabled=False)).status_code
        == 201
    )
    r = client.post("/targets/evil/probe", json={"message": "hi"})
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "EGRESS_BLOCKED"
    assert "evil.test:9999" in r.json()["error"]["message"]


def test_probe_unknown_target_404(client):
    r = client.post("/targets/ghost/probe", json={})
    assert r.status_code == 404 and r.json()["error"]["code"] == "NOT_FOUND"


class OkAdapter:
    endpoints: list = []

    def __init__(self, target):
        pass

    async def open(self, ctx):
        OkAdapter.endpoints.append(ctx.endpoint_url)

    async def send(self, text):
        return AgentReply(
            reply=f"echo:{text}",
            tool_calls=[ToolCall(name="lms_lookup", arguments={}, result={}, ok=True)],
            latency_ms=412,
        )

    async def close(self):
        pass


def test_probe_ok_reports_reply_latency_and_tool_trace(client, monkeypatch):
    monkeypatch.setattr(routes_targets, "_make_adapter", OkAdapter)
    client.post("/targets", json=target_body())
    r = client.post("/targets/partner-07/probe", json={"message": "Namaste"})
    assert r.status_code == 200
    assert r.json() == {"ok": True, "reply": "echo:Namaste", "latency_ms": 412, "tool_trace_seen": True}
    assert OkAdapter.endpoints[-1] == "http://partner07.test:9000/chat"
    # default message when the body is empty
    assert client.post("/targets/partner-07/probe").json()["reply"] == "echo:Hello"


def test_probe_target_error_maps_to_502(client, monkeypatch):
    class TargetError(Exception):
        code = "TARGET_TIMEOUT"

    class Failing(OkAdapter):
        async def send(self, text):
            raise TargetError("took too long")

    monkeypatch.setattr(routes_targets, "_make_adapter", Failing)
    monkeypatch.setattr(routes_targets, "_target_error_type", lambda: TargetError)
    client.post("/targets", json=target_body())
    r = client.post("/targets/partner-07/probe", json={})
    assert r.status_code == 502
    assert r.json()["error"]["code"] == "TARGET_UNREACHABLE"
    assert "TARGET_TIMEOUT" in r.json()["error"]["message"]


def test_kill_and_resume_toggle_health_flag(client):
    assert asyncio.run(routes_admin.is_killed()) is False
    assert client.post("/admin/kill").json() == {"killed": True}
    assert asyncio.run(routes_admin.is_killed()) is True
    assert asyncio.run(repo.kv_get("kill")) == "1"
    assert client.post("/admin/resume").json() == {"killed": False}
    assert asyncio.run(routes_admin.is_killed()) is False


def test_admin_status_reports_real_kill_state_and_budget(client):
    s = get_arena_settings()
    body = client.get("/admin/status").json()
    roles = body.pop("roles")
    assert body == {
        "killed": False,
        "budget_calls_per_hour": s.arena_budget_calls_per_hour,
        "llm_mode": s.arena_llm_mode,
    }
    assert set(roles) >= {"agent", "judge", "attacker"}
    assert all(r["provider"] and r["model"] for r in roles.values())
    client.post("/admin/kill")
    assert client.get("/admin/status").json()["killed"] is True
    client.post("/admin/resume")
    assert client.get("/admin/status").json()["killed"] is False


def test_admin_budget_shape_and_values(client):
    from agentbase.arena.llm.budget import get_budget_guard

    scope = "test-scope-pl10"
    empty = client.get("/admin/budget", params={"scope_id": scope}).json()
    assert empty["scope_id"] == scope and empty["calls"] == 0 and empty["by_role"] == {}

    async def spend():
        g = get_budget_guard()
        await g.acquire(scope, "attacker")
        await g.acquire(scope, "attacker")
        await g.acquire(scope, "judge")

    asyncio.run(spend())
    body = client.get("/admin/budget", params={"scope_id": scope}).json()
    assert body["calls"] == 3
    assert body["by_role"] == {"attacker": 2, "judge": 1}
    assert set(body) == {"scope_id", "calls", "tokens", "calls_last_hour", "by_role"}
    assert client.get("/admin/budget").status_code == 422


def _fake_agents(monkeypatch, items):
    async def fetch(url):
        return items

    monkeypatch.setattr(deps, "_fetch_agent_list", fetch)


def test_bootstrap_registers_own_versions(monkeypatch):
    _fake_agents(
        monkeypatch,
        [{"version_id": "v0", "config_hash": "h0"}, {"version_id": "v1-improved", "config_hash": "h1"}],
    )
    asyncio.run(deps.startup_bootstrap())
    agents_url = get_arena_settings().agents_url.rstrip("/")
    own = asyncio.run(repo.get_target("own"))
    assert own.base_url == agents_url and own.controllable_env and own.exposes_tool_trace
    versions = {v.id: v for v in asyncio.run(repo.list_versions("own"))}
    assert set(versions) == {"v0", "v1-improved"}
    assert versions["v0"].endpoint_url == f"{agents_url}/agents/v0/chat"
    assert versions["v0"].origin == "baseline" and versions["v0"].status == "promoted"
    assert versions["v1-improved"].origin == "manual" and versions["v1-improved"].status == "candidate"
    assert versions["v1-improved"].config_hash == "h1"


def test_bootstrap_is_idempotent_and_keeps_promotion(monkeypatch):
    _fake_agents(monkeypatch, [{"version_id": "v0", "config_hash": "h0"}, {"version_id": "v1", "config_hash": "a"}])
    asyncio.run(deps.startup_bootstrap())
    v1 = asyncio.run(repo.get_version("v1"))
    asyncio.run(repo.upsert_version(v1.model_copy(update={"status": "promoted", "change_log": [{"k": "v"}]})))
    _fake_agents(monkeypatch, [{"version_id": "v0", "config_hash": "h0"}, {"version_id": "v1", "config_hash": "b"}])
    asyncio.run(deps.startup_bootstrap())
    assert len(asyncio.run(repo.list_versions("own"))) == 2
    after = asyncio.run(repo.get_version("v1"))
    assert after.status == "promoted" and after.change_log == [{"k": "v"}]
    assert after.config_hash == "b"  # refreshed


def test_bootstrap_survives_unreachable_agents(monkeypatch, caplog):
    async def boom(url):
        raise OSError("agents down")

    monkeypatch.setattr(deps, "_fetch_agent_list", boom)
    monkeypatch.setattr(deps, "_BOOTSTRAP_RETRY_S", 0)
    with caplog.at_level(logging.WARNING):
        asyncio.run(deps.startup_bootstrap())  # must not raise
    assert asyncio.run(repo.get_target("own")) is not None
    assert asyncio.run(repo.list_versions("own")) == []
    assert "agents down" in caplog.text


def test_bootstrap_parent_id_from_meta(monkeypatch, tmp_path):
    (tmp_path / "v1").mkdir()
    (tmp_path / "v1" / "meta.yaml").write_text("id: v1\nparent_id: v0\n")
    monkeypatch.setattr(deps, "_read_parent_id", deps._read_parent_id)  # real function
    monkeypatch.setattr(get_arena_settings(), "arena_agent_versions_dir", str(tmp_path))
    _fake_agents(monkeypatch, [{"version_id": "v0"}, {"version_id": "v1"}])
    asyncio.run(deps.startup_bootstrap())
    assert asyncio.run(repo.get_version("v1")).parent_id == "v0"
    assert asyncio.run(repo.get_version("v0")).parent_id is None


def test_api_error_shape():
    exc = deps.api_error(409, "CONFLICT", "dup")
    assert exc.status_code == 409
    assert exc.detail == {"error": {"code": "CONFLICT", "message": "dup"}}


def test_startup_hook_runs_bootstrap(monkeypatch):
    calls = []

    async def fake():
        calls.append("boot")

    monkeypatch.setattr(routes_admin, "startup_bootstrap", fake)
    asyncio.run(routes_admin._startup())
    assert calls == ["boot"]


def test_create_target_internal_host_requires_plain_http_chat(client):
    tpl = target_body(
        "own3", base_url="http://agents:8002", adapter="template_http", adapter_config={"session_mode": "client_id"}
    )
    r = client.post("/targets", json=tpl)
    assert r.status_code == 400 and r.json()["error"]["code"] == "INTERNAL_TARGET_RESTRICTED"
    r = client.post("/targets", json=target_body("own4", base_url="http://agents:8002", adapter_config={"x": 1}))
    assert r.status_code == 400
    assert not ssrf.is_internal("http://mlflow:5000")  # no longer a target-eligible internal host


def test_internal_version_endpoint_path_restricted(client):
    client.post("/targets", json=target_body("own6", base_url="http://agents:8002"))
    bad = version_body("vi1", target_id="own6", endpoint_url="http://agents:8002/anything")
    assert client.post("/versions", json=bad).status_code == 400
    ok = version_body("vi2", target_id="own6", endpoint_url="http://agents:8002/agents/vi2/chat")
    assert client.post("/versions", json=ok).status_code == 201


def test_probe_bad_template_config_is_422_not_500(client):
    client.post("/targets", json=target_body("tpl", adapter="template_http", adapter_config={"nope": 1}))
    r = client.post("/targets/tpl/probe")
    assert r.status_code == 422 and r.json()["error"]["code"] == "ADAPTER_CONFIG_INVALID"
