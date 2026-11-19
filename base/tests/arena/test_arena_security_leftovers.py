"""Security leftovers: DNS pinning, metadata set, Jinja caps, internal-host restriction, file-error redaction."""

import asyncio
import http.server
import threading

import httpx
import pytest
import yaml

from agentbase.arena.adapters import template_http as th
from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import TargetSpec
from agentbase.arena.sandbox import ssrf
from agentbase.arena.sandbox.transport import Allowlist, SandboxedTransport

PUBLIC_IP = "93.184.216.34"


@pytest.fixture(autouse=True)
def cfg_dir(monkeypatch, tmp_path):
    s = get_arena_settings().model_copy(update={"arena_config_dir": str(tmp_path)})
    monkeypatch.setattr(ssrf, "get_arena_settings", lambda: s)
    monkeypatch.setattr(th, "get_arena_settings", lambda: s)
    (tmp_path / "targets").mkdir()
    return tmp_path


def _allowlist(url_host="rebind.test", port=80):
    async def loader():
        return [TargetSpec(id="t", name="t", owner="o", base_url=f"http://{url_host}:{port}")]

    return Allowlist(loader)


def test_transport_pins_validated_ip_and_resolves_once():
    calls = []
    seen = []

    async def resolver(host, port):
        calls.append(host)
        return [PUBLIC_IP] if len(calls) == 1 else ["10.0.0.5"]  # a second lookup would be the rebinding answer

    def handler(req):
        seen.append(req)
        return httpx.Response(200)

    async def go():
        t = SandboxedTransport(_allowlist(), httpx.MockTransport(handler), resolver=resolver)
        async with httpx.AsyncClient(transport=t) as c:
            await c.get("http://rebind.test:80/x")

    asyncio.run(go())
    assert calls == ["rebind.test"]
    assert seen[0].url.host == PUBLIC_IP
    assert seen[0].headers["host"] == "rebind.test"
    assert seen[0].extensions["sni_hostname"] == "rebind.test"


def test_transport_blocks_when_any_address_is_internal():
    async def resolver(host, port):
        return [PUBLIC_IP, "10.0.0.5"]

    async def go():
        t = SandboxedTransport(_allowlist(), httpx.MockTransport(lambda r: httpx.Response(200)), resolver=resolver)
        async with httpx.AsyncClient(transport=t) as c:
            await c.get("http://rebind.test:80/x")

    with pytest.raises(ssrf.SsrfBlocked):
        asyncio.run(go())


def test_pinned_connection_reaches_local_server_with_original_host(cfg_dir):
    (cfg_dir / "targets" / "approved_hosts.yaml").write_text(yaml.safe_dump([{"cidr": "127.0.0.1/32"}]))
    got = {}

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            got["host"] = self.headers["Host"]
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    async def resolver(host, p):
        return ["127.0.0.1"]

    async def go():
        t = SandboxedTransport(_allowlist("pinned.test", port), resolver=resolver)
        async with httpx.AsyncClient(transport=t) as c:
            return await c.get(f"http://pinned.test:{port}/")

    try:
        r = asyncio.run(go())
    finally:
        srv.shutdown()
    assert r.text == "ok" and got["host"] == f"pinned.test:{port}"


@pytest.mark.parametrize(
    "ip", ["169.254.170.2", "169.254.170.23", "fd00:ec2::23", "100.100.100.200", "168.63.129.16"]
)
def test_extra_metadata_addresses_always_blocked(ip, cfg_dir):
    (cfg_dir / "targets" / "approved_hosts.yaml").write_text(yaml.safe_dump([{"cidr": "0.0.0.0/0"}, {"cidr": ip}]))
    host = f"[{ip}]" if ":" in ip else ip
    with pytest.raises(ssrf.SsrfBlocked):
        asyncio.run(ssrf.check_target_url(f"http://{host}/"))


def test_mlflow_not_a_default_internal_host():
    assert "mlflow" not in get_arena_settings().arena_internal_hosts


@pytest.mark.parametrize(
    "tpl",
    [
        "{{ 'x' * 100000 }}",
        "{{ (9 ** 99) ** 99999 }}",
        "{{ 10 ** 100000 }}",
        "{{ 'x'.ljust(10**9) }}",
        "{{ '%999999d' % 1 }}",
    ],
)
def test_jinja_bombs_refused(tpl):
    with pytest.raises(th.TemplateConfigError):
        th._render(tpl, {}, "t")


def test_jinja_normal_ops_and_output_cap():
    assert th._render("{{ 3 * 4 }}{{ 'ab' * 3 }}{{ 2 ** 10 }}", {}, "t") == "12ababab1024"
    with pytest.raises(th.TemplateConfigError):
        th._render("{{ message }}", {"message": "x" * (th.MAX_RENDERED_CHARS + 1)}, "t")


def test_body_size_cap(monkeypatch):
    monkeypatch.setattr(th, "MAX_BODY_BYTES", 10)
    spec = th.CallSpec(method="post", path="/p", body="{{ message }}", reply_jsonpath="$.r")

    async def go():
        a = th.TemplateHttpAdapter(
            th.TemplateConfig(session_mode="client_id", send=spec),
            httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={}))),
        )
        target = TargetSpec(id="t", name="t", owner="o", base_url="http://ext:9", adapter="template_http")
        from agentbase.arena.adapters.base import AdapterContext

        await a.open(AdapterContext(session_id="s", target=target, endpoint_url="http://ext:9/chat"))
        await a.send("y" * 50)

    with pytest.raises(th.TemplateConfigError, match="rendered larger"):
        asyncio.run(go())


def test_file_template_errors_do_not_echo_operator_values(cfg_dir, caplog):
    (cfg_dir / "targets" / "bad.yaml").write_text(
        yaml.safe_dump({"session_mode": "client_id", "send": {"method": "post", "path": "/x", "bogus": "SECRET-VAL"}})
    )
    (cfg_dir / "targets" / "notmap.yaml").write_text("- SECRET-VAL\n")
    (cfg_dir / "targets" / "badjp.yaml").write_text(
        yaml.safe_dump(
            {"session_mode": "client_id", "send": {"method": "post", "path": "/x", "reply_jsonpath": "$[SECRET-VAL"}}
        )
    )
    for name in ("bad.yaml", "notmap.yaml", "badjp.yaml", "missing.yaml"):
        t = TargetSpec(id="t", name="t", owner="o", base_url="http://ext:9", adapter="template_http",
                       adapter_config={"file": name})
        with pytest.raises(th.TemplateConfigError) as ei:
            th.load_template_config(t)
        assert "SECRET-VAL" not in str(ei.value) and str(cfg_dir) not in str(ei.value)
    assert "SECRET-VAL" in caplog.text  # details are logged for the operator
