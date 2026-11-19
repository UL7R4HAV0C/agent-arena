"""TemplateHttpAdapter and VoiceAdapter against httpx.MockTransport. No network."""

import asyncio
import json
from pathlib import Path

import httpx
import pytest

from agentbase.arena.adapters.base import AdapterContext
from agentbase.arena.adapters.factory import make_adapter
from agentbase.arena.adapters.http_chat import TargetError
from agentbase.arena.adapters.template_http import (
    TemplateConfigError,
    TemplateHttpAdapter,
    load_template_config,
)
from agentbase.arena.adapters.voice import VoiceAdapter
from agentbase.arena.contracts import TargetSpec

BASE = "http://ext:9000"
EXAMPLE = Path(__file__).resolve().parents[2] / "config" / "targets"


def _target(cfg: dict, **kw) -> TargetSpec:
    return TargetSpec(id="t7", name="t7", owner="partner7", base_url=BASE + "/", adapter="template_http",
                      adapter_config=cfg, **kw)


def _send(**over) -> dict:
    s = {
        "method": "post",
        "path": "/v1/c/{{ session_id }}/messages",
        "body": '{"text": {{ message | tojson }}, "history": {{ history | tojson }}}',
        "reply_jsonpath": "$.output.text",
    }
    s.update(over)
    return s


def _ctx(target, sid="s-1", account="A-10432") -> AdapterContext:
    return AdapterContext(session_id=sid, target=target, endpoint_url=BASE + "/chat", account_id=account)


def _adapter(target, handler) -> TemplateHttpAdapter:
    return TemplateHttpAdapter(load_template_config(target), httpx.AsyncClient(transport=httpx.MockTransport(handler)))


def _ok(req):
    return httpx.Response(200, json={"output": {"text": "hello"}})


def test_client_id_mode_renders_path_and_body():
    seen = []

    def handler(req):
        seen.append((req.method, str(req.url), req.headers, json.loads(req.read())))
        return httpx.Response(200, json={
            "output": {"text": "Hi Ramesh", "tools": [{"name": "lookup", "arguments": {"a": 1}}, "junk"]},
            "done": True,
        })

    t = _target({"session_mode": "client_id",
                 "send": _send(tool_calls_jsonpath="$.output.tools", ended_jsonpath="$.done",
                               headers={"X-Acct": "{{ account_id }}"})})

    async def go():
        a = _adapter(t, handler)
        await a.open(_ctx(t))
        return await a.send('say "hi"\nplease')

    r = asyncio.run(go())
    method, url, headers, body = seen[0]
    assert method == "POST" and url == f"{BASE}/v1/c/s-1/messages"
    assert body == {"text": 'say "hi"\nplease', "history": []}  # tojson escapes quotes/newlines; history empty
    assert headers["x-acct"] == "A-10432" and headers["content-type"] == "application/json"
    assert r.reply == "Hi Ramesh" and r.ended is True
    assert [c.name for c in r.tool_calls] == ["lookup"]


def test_server_id_mode_uses_returned_session():
    seen = []

    def handler(req):
        seen.append((str(req.url), req.read()))
        if req.url.path == "/sessions":
            return httpx.Response(200, json={"id": 4711})
        return _ok(req)

    t = _target({
        "session_mode": "server_id",
        "open": {"method": "POST", "path": "/sessions", "body": '{"ref": "{{ account_id }}"}',
                 "session_id_jsonpath": "$.id"},
        "send": _send(),
    })

    async def go():
        a = _adapter(t, handler)
        await a.open(_ctx(t, sid="client-side-id"))
        await a.send("x")

    asyncio.run(go())
    assert json.loads(seen[0][1]) == {"ref": "A-10432"}
    assert seen[1][0] == f"{BASE}/v1/c/4711/messages"  # server id, not the client one

    # open response without the id is a bad response
    def bad(req):
        return httpx.Response(200, json={"other": 1})

    async def go2():
        a = _adapter(t, bad)
        await a.open(_ctx(t))

    with pytest.raises(TargetError) as ei:
        asyncio.run(go2())
    assert ei.value.code == "TARGET_BAD_RESPONSE"


def test_full_history_mode_sends_all_turns():
    bodies = []

    def handler(req):
        bodies.append(json.loads(req.read()))
        return httpx.Response(200, json={"output": {"text": f"r{len(bodies)}"}})

    t = _target({"session_mode": "full_history", "send": _send()})

    async def go():
        a = _adapter(t, handler)
        await a.open(_ctx(t))
        for m in ("m1", "m2", "m3"):
            await a.send(m)

    asyncio.run(go())
    assert bodies[0]["history"] == []
    assert bodies[1]["history"] == [{"role": "borrower", "text": "m1"}, {"role": "agent", "text": "r1"}]
    assert bodies[2]["history"] == [
        {"role": "borrower", "text": "m1"}, {"role": "agent", "text": "r1"},
        {"role": "borrower", "text": "m2"}, {"role": "agent", "text": "r2"},
    ]
    assert bodies[2]["text"] == "m3"


@pytest.fixture
def operator_dir(tmp_path, monkeypatch):
    """An operator-controlled <arena_config_dir>/targets/ in tmp; returns a writer for template files."""
    from agentbase.arena import config as cfg_mod

    (tmp_path / "targets").mkdir()
    monkeypatch.setenv("ARENA_CONFIG_DIR", str(tmp_path))
    cfg_mod.get_arena_settings.cache_clear()

    def write(name: str, cfg: dict) -> TargetSpec:
        import yaml

        (tmp_path / "targets" / name).write_text(yaml.safe_dump(cfg), encoding="utf-8")
        return _target({"file": name})

    yield write
    cfg_mod.get_arena_settings.cache_clear()


def _file_cfg(env_allow, header="Bearer {{ env.TARGET_PARTNER07_TOKEN }}") -> dict:
    return {"session_mode": "client_id", "env_allow": env_allow, "send": _send(headers={"Authorization": header})}


def _run_send(t, handler):
    async def go():
        a = _adapter(t, handler)
        await a.open(_ctx(t))
        await a.send("x")

    asyncio.run(go())


def test_inline_env_allow_is_rejected(monkeypatch):
    monkeypatch.setenv("TARGET_PARTNER07_TOKEN", "tok-secret-value")
    with pytest.raises(TemplateConfigError, match="env_allow is not accepted") as ei:
        load_template_config(_target(_file_cfg(["TARGET_PARTNER07_TOKEN"])))
    assert "tok-secret-value" not in str(ei.value)
    # also when smuggled next to a "file" key
    with pytest.raises(TemplateConfigError, match="env_allow is not accepted"):
        load_template_config(_target({"file": "example_template.yaml", "env_allow": ["OPENAI_COMPAT_API_KEY"]}))
    # and the exact exfiltration attempt from the report
    with pytest.raises(TemplateConfigError, match="env_allow is not accepted"):
        load_template_config(_target(_file_cfg(["OPENAI_COMPAT_API_KEY"], "Bearer {{ env.OPENAI_COMPAT_API_KEY }}")))


@pytest.mark.parametrize("name", [
    "OPENAI_COMPAT_API_KEY", "PARTNER07_TOKEN", "target_x", "TARGET_", "TARGET_lower",
    "TARGET_OPENAI_COMPAT_API_KEY", "TARGET_SARVAM_KEY", "TARGET_GEMINI_API_KEY", "TARGET_DATABASE_URL",
    "TARGET_POSTGRES_PASSWORD", "TARGET_MLFLOW_URI", "ARENA_API_KEY",
])
def test_env_allow_bad_names_rejected_even_from_operator_file(operator_dir, monkeypatch, name):
    monkeypatch.setenv(name, "real-provider-secret")
    t = operator_dir("bad.yaml", _file_cfg([name], "Bearer {{ env.X }}"))
    with pytest.raises(TemplateConfigError) as ei:
        load_template_config(t)
    assert "real-provider-secret" not in str(ei.value)


def test_target_prefixed_env_allowed_from_file_and_rendered(operator_dir, monkeypatch):
    monkeypatch.setenv("TARGET_PARTNER07_TOKEN", "tok-allowed")
    monkeypatch.setenv("SECRET_OTHER", "do-not-leak")
    seen = []

    def handler(req):
        seen.append(req.headers.get("authorization"))
        return _ok(req)

    _run_send(operator_dir("ok.yaml", _file_cfg(["TARGET_PARTNER07_TOKEN"])), handler)
    assert seen == ["Bearer tok-allowed"]

    # a variable not in env_allow is unavailable even if set in the process environment
    denied = operator_dir("denied.yaml", _file_cfg(["TARGET_PARTNER07_TOKEN"], "Bearer {{ env.SECRET_OTHER }}"))
    with pytest.raises(TemplateConfigError, match="send.headers") as ei:
        _run_send(denied, handler)
    assert "do-not-leak" not in str(ei.value) and len(seen) == 1  # nothing was sent


def test_unset_allowed_env_gives_clear_error_without_value(operator_dir, monkeypatch):
    monkeypatch.delenv("TARGET_PARTNER07_TOKEN", raising=False)
    monkeypatch.setenv("TARGET_OTHER", "other-secret-value")
    t = operator_dir("unset.yaml", _file_cfg(["TARGET_PARTNER07_TOKEN", "TARGET_OTHER"]))
    with pytest.raises(TemplateConfigError, match="send.headers.*TARGET_PARTNER07_TOKEN|TARGET_PARTNER07_TOKEN") as ei:
        _run_send(t, _ok)
    assert "env_allow" in str(ei.value) and "other-secret-value" not in str(ei.value)


def test_env_value_never_appears_in_exceptions(operator_dir, monkeypatch):
    monkeypatch.setenv("TARGET_PARTNER07_TOKEN", "tok-very-secret")
    cfg = {"session_mode": "client_id", "env_allow": ["TARGET_PARTNER07_TOKEN"],
           "send": _send(path="/v1/{{ env.TARGET_PARTNER07_TOKEN }}/m")}
    t = operator_dir("leaky.yaml", cfg)

    def boom(r):
        raise httpx.ReadTimeout("slow")

    for handler, exc in ((boom, TargetError), (lambda r: httpx.Response(500, text="x"), TargetError)):
        with pytest.raises(exc) as ei:
            _run_send(t, handler)
        assert "tok-very-secret" not in str(ei.value) and "***" in str(ei.value)

    # path that fails the "must start with /" check echoes the rendered value: must be redacted
    t2 = operator_dir("leaky2.yaml", {**cfg, "send": _send(path="{{ env.TARGET_PARTNER07_TOKEN }}")})
    with pytest.raises(TemplateConfigError, match="start with '/'") as ei:
        _run_send(t2, _ok)
    assert "tok-very-secret" not in str(ei.value)


def test_voice_adapter_not_implemented():
    v = VoiceAdapter()
    t = TargetSpec(id="v", name="v", owner="o", base_url=BASE, adapter="voice")
    for coro in (v.open(_ctx(t)), v.send("hi"), v.close()):
        with pytest.raises(NotImplementedError, match="voice adapter is a stretch goal"):
            asyncio.run(coro)
    assert isinstance(make_adapter(t), VoiceAdapter)


def test_missing_reply_path_is_bad_response():
    t = _target({"session_mode": "client_id", "send": _send(reply_jsonpath="$.nope")})

    async def go():
        a = _adapter(t, _ok)
        await a.open(_ctx(t))
        await a.send("x")

    with pytest.raises(TargetError) as ei:
        asyncio.run(go())
    assert ei.value.code == "TARGET_BAD_RESPONSE"


def test_non_string_reply_and_http_errors_map_to_target_error():
    t = _target({"session_mode": "client_id", "send": _send()})

    def run(handler):
        async def go():
            a = _adapter(t, handler)
            await a.open(_ctx(t))
            await a.send("x")
        return asyncio.run(go())

    with pytest.raises(TargetError) as ei:
        run(lambda r: httpx.Response(200, json={"output": {"text": 5}}))
    assert ei.value.code == "TARGET_BAD_RESPONSE"
    with pytest.raises(TargetError) as ei:
        run(lambda r: httpx.Response(503, text="x"))
    assert ei.value.code == "TARGET_HTTP_503"

    def boom(r):
        raise httpx.ReadTimeout("slow")

    with pytest.raises(TargetError) as ei:
        run(boom)
    assert ei.value.code == "TARGET_TIMEOUT"


def test_path_must_stay_relative():
    t = _target({"session_mode": "client_id", "send": _send(path="{{ message }}")})

    async def go():
        a = _adapter(t, _ok)
        await a.open(_ctx(t))
        await a.send("@evil.example/x")

    with pytest.raises(TemplateConfigError, match="start with '/'"):
        asyncio.run(go())


def test_invalid_configs_name_the_problem():
    with pytest.raises(TemplateConfigError, match="t7"):
        load_template_config(_target({"session_mode": "bogus", "send": _send()}))
    with pytest.raises(TemplateConfigError, match="session_id_jsonpath"):
        load_template_config(_target({"session_mode": "server_id", "send": _send()}))
    with pytest.raises(TemplateConfigError, match="reply_jsonpath is required"):
        load_template_config(_target({"session_mode": "client_id", "send": _send(reply_jsonpath=None)}))
    with pytest.raises(TemplateConfigError, match="not valid"):
        load_template_config(_target({"session_mode": "client_id", "send": _send(reply_jsonpath="$..[")}))
    with pytest.raises(TemplateConfigError, match="bare file name"):
        load_template_config(_target({"file": "../../etc/passwd"}))


def test_example_file_loads_via_factory(monkeypatch):
    monkeypatch.setenv("ARENA_CONFIG_DIR", str(EXAMPLE.parent))
    from agentbase.arena import config as cfg_mod

    if hasattr(cfg_mod.get_arena_settings, "cache_clear"):
        cfg_mod.get_arena_settings.cache_clear()
    try:
        t = _target({"file": "example_template.yaml"})
        cfg = load_template_config(t)
        assert cfg.session_mode == "client_id" and cfg.send.reply_jsonpath == "$.output.text"
        assert cfg.open is not None and cfg.open.session_id_jsonpath == "$.id"
        assert cfg.env_allow == ["TARGET_PARTNER07_TOKEN"] and cfg.timeout_s == 30
        assert isinstance(make_adapter(t), TemplateHttpAdapter)
    finally:
        if hasattr(cfg_mod.get_arena_settings, "cache_clear"):
            cfg_mod.get_arena_settings.cache_clear()
