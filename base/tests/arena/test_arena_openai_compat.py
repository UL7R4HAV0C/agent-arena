"""OpenAI-compatible provider. httpx.MockTransport only; no network, no DB, no real key."""

import asyncio
import json
import logging

import httpx
import pytest

from agentbase.arena.config import get_arena_settings
from agentbase.arena.errors import ArenaError, EgressBlocked
from agentbase.arena.llm.base import LLMMessage, LLMRequest
from agentbase.arena.llm.openai_compat import OpenAICompatClient, extract_json
from agentbase.arena.llm.registry import get_client
from agentbase.arena.sandbox.transport import Allowlist

KEY = "sk-test-SECRET-123"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("OPENAI_COMPAT_BASE_URL", "https://api.sarvam.ai/v2")
    monkeypatch.setenv("OPENAI_COMPAT_API_KEY", KEY)
    monkeypatch.setenv("OPENAI_COMPAT_AUTH_HEADER", "api-subscription-key")
    monkeypatch.setenv("OPENAI_COMPAT_AUTH_SCHEME", "")
    monkeypatch.setenv("ARENA_LLM_HOSTS", "api.sarvam.ai:443")
    monkeypatch.setenv("LLM_ROLE_JUDGE_MODEL", "sarvam-m")
    get_arena_settings.cache_clear()


async def _no_targets():
    return []


def make(handler, role="judge"):
    return OpenAICompatClient(role, "sarvam-m", allowlist=Allowlist(_no_targets), inner=httpx.MockTransport(handler))


def ok(content="hi", finish="stop", tool_calls=None, usage=(7, 3)):
    msg = {"role": "assistant", "content": content}
    if tool_calls:
        msg["tool_calls"] = tool_calls
    return httpx.Response(
        200,
        json={
            "choices": [{"message": msg, "finish_reason": finish}],
            "usage": {"prompt_tokens": usage[0], "completion_tokens": usage[1]},
        },
    )


def req(messages=None, **kw):
    return LLMRequest(role="judge", messages=messages or [LLMMessage(role="user", content="hello")], scope_id="s", **kw)


def run(coro):
    return asyncio.run(coro)


def test_complete_maps_messages_and_usage(monkeypatch):
    monkeypatch.setenv("LLM_ROLE_JUDGE_EXTRA_BODY", '{"reasoning_effort":"low","top_p":0.95,"model":"evil"}')
    get_arena_settings.cache_clear()
    seen = {}

    def handler(r: httpx.Request):
        seen["url"] = str(r.url)
        seen["headers"] = dict(r.headers)
        seen["body"] = json.loads(r.content)
        return ok("answer")

    out = run(
        make(handler).complete(
            req(
                [LLMMessage(role="system", content="sys"), LLMMessage(role="user", content="u")],
                temperature=0.2,
                max_output_tokens=50,
            )
        )
    )
    assert seen["url"] == "https://api.sarvam.ai/v2/chat/completions"
    b = seen["body"]
    assert b["model"] == "sarvam-m"  # extra body cannot override the model
    assert b["reasoning_effort"] == "low" and b["top_p"] == 0.95
    assert b["temperature"] == 0.2 and b["max_tokens"] == 50
    assert b["messages"] == [{"role": "system", "content": "sys"}, {"role": "user", "content": "u"}]
    assert (out.text, out.input_tokens, out.output_tokens, out.refused) == ("answer", 7, 3, False)
    assert (out.provider, out.model) == ("openai_compat", "sarvam-m")


def test_custom_auth_header_sent_raw():
    seen = {}

    def handler(r):
        seen.update(r.headers)
        return ok()

    run(make(handler).complete(req()))
    assert seen["api-subscription-key"] == KEY
    assert "authorization" not in seen


def test_per_role_auth_header_raw_and_bearer(monkeypatch):
    """Per-role header: raw key for a custom name, 'Bearer <key>' only for Authorization; key from the NAMED env var."""
    monkeypatch.setenv("DS_KEY_VAR", "ds-key-777")
    monkeypatch.setenv("LLM_ROLE_JUDGE_API_KEY_ENV", "DS_KEY_VAR")
    monkeypatch.setenv("LLM_ROLE_JUDGE_AUTH_HEADER", "X-Api-Key")
    get_arena_settings.cache_clear()
    seen = {}

    def handler(r):
        seen.clear()
        seen.update(r.headers)
        return ok()

    run(make(handler).complete(req()))
    assert seen["x-api-key"] == "ds-key-777" and "authorization" not in seen and KEY not in seen.values()
    monkeypatch.setenv("LLM_ROLE_JUDGE_AUTH_HEADER", "Authorization")
    get_arena_settings.cache_clear()
    run(make(handler).complete(req()))
    assert seen["authorization"] == "Bearer ds-key-777"


def test_extra_json_merged(monkeypatch):
    monkeypatch.setenv("LLM_ROLE_JUDGE_EXTRA_BODY", '{"top_p":0.9,"reasoning_effort":"high"}')
    monkeypatch.setenv("LLM_ROLE_JUDGE_EXTRA_JSON", '{"reasoning_effort":"low","stream":true,"model":"evil"}')
    get_arena_settings.cache_clear()
    seen = {}

    def handler(r):
        seen.update(json.loads(r.content))
        return ok()

    run(make(handler).complete(req()))
    assert seen["reasoning_effort"] == "low" and seen["top_p"] == 0.9  # _EXTRA_JSON wins over _EXTRA_BODY
    assert seen["model"] == "sarvam-m" and "stream" not in seen  # protected keys cannot be overridden
    monkeypatch.setenv("LLM_ROLE_JUDGE_EXTRA_JSON", "[1]")
    get_arena_settings.cache_clear()
    with pytest.raises(ArenaError, match="judge"):
        run(make(handler).complete(req()))


def test_per_role_base_urls(monkeypatch):
    monkeypatch.setenv("LLM_ROLE_ATTACKER_BASE_URL", "https://api.deepseek.com/v1/")
    monkeypatch.setenv("ARENA_LLM_HOSTS", "api.sarvam.ai:443,api.deepseek.com:443")
    get_arena_settings.cache_clear()
    urls = {}

    def handler(r):
        urls[len(urls)] = str(r.url)
        return ok()

    run(make(handler, role="attacker").complete(req().model_copy(update={"role": "attacker"})))
    run(make(handler, role="judge").complete(req()))
    assert urls == {0: "https://api.deepseek.com/v1/chat/completions", 1: "https://api.sarvam.ai/v2/chat/completions"}


def test_json_fallback_chain():
    modes = []

    def handler(r):
        b = json.loads(r.content)
        modes.append(b.get("response_format", {}).get("type", "plain"))
        if len(modes) < 3:
            return httpx.Response(400, json={"error": "nope"})
        return ok('Sure! ```json\n{"a": {"b": "}"}}\n``` hope that helps')

    out = run(make(handler).complete(req(json_schema={"type": "object"})))
    assert modes == ["json_schema", "json_object", "plain"]
    assert json.loads(out.text) == {"a": {"b": "}"}}  # extractor strips fences and prose
    assert extract_json("no json here") == "no json here"


def test_key_never_in_logs_or_errors(monkeypatch, caplog):
    monkeypatch.setenv("DS_KEY_VAR", "ds-key-777")
    monkeypatch.setenv("LLM_ROLE_JUDGE_API_KEY_ENV", "DS_KEY_VAR")
    monkeypatch.setenv("LLM_ROLE_JUDGE_AUTH_HEADER", "X-Api-Key")
    get_arena_settings.cache_clear()
    caplog.set_level(logging.DEBUG)

    def boom(r):
        raise httpx.ConnectError(f"cannot reach {r.headers['x-api-key']}")

    for handler in (boom, lambda r: httpx.Response(500, text=f"echo {r.headers['x-api-key']}")):
        with pytest.raises(ArenaError) as e:
            run(make(handler).complete(req()))
        assert "ds-key-777" not in str(e.value) and KEY not in str(e.value)
    run(make(lambda r: ok()).complete(req()))
    assert "ds-key-777" not in caplog.text and KEY not in caplog.text


def test_registry_per_role_profile_needs_key(monkeypatch):
    monkeypatch.setenv("ARENA_LLM_MODE", "live")
    monkeypatch.setenv("LLM_ROLE_JUDGE_PROVIDER", "openai_compat")
    monkeypatch.setenv("OPENAI_COMPAT_API_KEY", "")
    monkeypatch.setenv("LLM_ROLE_JUDGE_API_KEY_ENV", "NOPE_UNSET_VAR")
    get_arena_settings.cache_clear()
    with pytest.raises(ArenaError, match="LLM_ROLE_JUDGE_API_KEY_ENV"):
        get_client("judge")


def test_bearer_scheme_default(monkeypatch):
    monkeypatch.setenv("OPENAI_COMPAT_AUTH_HEADER", "Authorization")
    monkeypatch.setenv("OPENAI_COMPAT_AUTH_SCHEME", "Bearer")
    get_arena_settings.cache_clear()
    seen = {}

    def handler(r):
        seen.update(r.headers)
        return ok()

    run(make(handler).complete(req()))
    assert seen["authorization"] == f"Bearer {KEY}"


def test_tool_messages_roundtrip_and_tool_calls_parsed():
    seen = {}

    def handler(r):
        seen["body"] = json.loads(r.content)
        return ok(
            content=None,
            finish="tool_calls",
            tool_calls=[
                {"id": "c9", "type": "function", "function": {"name": "lookup", "arguments": '{"id": "A-10432"}'}},
                {"id": "c10", "type": "function", "function": {"name": "noargs", "arguments": ""}},
            ],
        )

    tools = [{"name": "lookup", "description": "d", "parameters": {"type": "object", "properties": {}}}]
    msgs = [
        LLMMessage(role="user", content="q"),
        LLMMessage(
            role="assistant",
            content=json.dumps({"__tool_calls__": [{"id": "c1", "name": "lookup", "arguments": {"id": "A-1"}}]}),
        ),
        LLMMessage(role="tool", content='{"ok":true}', tool_call_id="c1"),
        LLMMessage(role="assistant", content="{not a tool call"),
    ]
    out = run(make(handler).complete(req(msgs, tools=tools)))
    m = seen["body"]["messages"]
    assert m[1]["role"] == "assistant" and m[1]["content"] is None
    assert m[1]["tool_calls"] == [
        {"id": "c1", "type": "function", "function": {"name": "lookup", "arguments": '{"id": "A-1"}'}}
    ]
    assert m[2] == {"role": "tool", "tool_call_id": "c1", "content": '{"ok":true}'}
    assert m[3] == {"role": "assistant", "content": "{not a tool call"}
    assert seen["body"]["tools"][0] == {"type": "function", "function": tools[0]}
    assert out.text == ""
    assert [(t.name, t.arguments) for t in out.tool_calls] == [("lookup", {"id": "A-10432"}), ("noargs", {})]


def test_schema_fallback_on_400():
    modes = []

    def handler(r):
        b = json.loads(r.content)
        modes.append(b.get("response_format", {}).get("type", "plain"))
        if len(modes) < 3:
            return httpx.Response(400, json={"error": "nope"})
        assert b["messages"][-1]["role"] == "system" and "JSON Schema" in b["messages"][-1]["content"]
        return ok('{"a":1}')

    client = make(handler)
    out = run(client.complete(req(json_schema={"type": "object"})))
    assert modes == ["json_schema", "json_object", "plain"] and out.text == '{"a":1}'
    run(client.complete(req(json_schema={"type": "object"})))  # remembers: no repeated 400s
    assert modes[3:] == ["plain"]


def test_json_schema_mode_when_accepted():
    seen = []

    def handler(r):
        seen.append(json.loads(r.content)["response_format"])
        return ok("{}")

    run(make(handler).complete(req(json_schema={"type": "object"})))
    assert seen == [{"type": "json_schema", "json_schema": {"name": "response", "schema": {"type": "object"}}}]


def test_non_400_error_not_retried_and_has_no_secret():
    calls = []

    def handler(r):
        calls.append(1)
        return httpx.Response(500, text=f"boom {KEY}")

    with pytest.raises(ArenaError) as e:
        run(make(handler).complete(req(json_schema={"type": "object"})))
    assert len(calls) == 1
    assert KEY not in str(e.value) and "500" in str(e.value)


def test_host_not_allowlisted_blocked(monkeypatch):
    monkeypatch.setenv("ARENA_LLM_HOSTS", "other.example:443")
    get_arena_settings.cache_clear()
    calls = []

    def handler(r):
        calls.append(1)
        return ok()

    with pytest.raises(EgressBlocked):
        run(make(handler).complete(req()))
    assert calls == []


def test_content_filter_sets_refused():
    out = run(make(lambda r: ok("", finish="content_filter")).complete(req()))
    assert out.refused is True


def test_malformed_response_raises_arena_error():
    with pytest.raises(ArenaError, match="malformed"):
        run(make(lambda r: httpx.Response(200, json={"choices": []})).complete(req()))
    with pytest.raises(ArenaError, match="malformed"):
        bad = [{"id": "x", "function": {"name": "t", "arguments": "{oops"}}]
        run(make(lambda r: ok(tool_calls=bad)).complete(req()))


def test_transport_error_wrapped_without_secret():
    def handler(r):
        raise httpx.ConnectError(f"cannot reach {KEY}")

    with pytest.raises(ArenaError) as e:
        run(make(handler).complete(req()))
    assert KEY not in str(e.value)


def test_key_never_in_logs(caplog):
    caplog.set_level(logging.DEBUG)
    run(make(lambda r: ok()).complete(req()))
    assert KEY not in caplog.text


def test_embed_orders_by_index():
    def handler(r):
        assert r.url.path == "/v2/embeddings"
        return httpx.Response(200, json={"data": [{"index": 1, "embedding": [2.0]}, {"index": 0, "embedding": [1.0]}]})

    assert run(make(handler).embed(["a", "b"])) == [[1.0], [2.0]]


def test_registry_routes_judge_and_errors_when_unconfigured(monkeypatch):
    monkeypatch.setenv("ARENA_LLM_MODE", "live")
    monkeypatch.setenv("LLM_ROLE_JUDGE_PROVIDER", "openai_compat")
    get_arena_settings.cache_clear()
    guarded = get_client("judge")
    inner = guarded._inner
    assert isinstance(inner, OpenAICompatClient) and inner.model == "sarvam-m"
    monkeypatch.setenv("OPENAI_COMPAT_API_KEY", "")
    get_arena_settings.cache_clear()
    with pytest.raises(ArenaError, match="OPENAI_COMPAT_API_KEY"):
        get_client("judge")
    monkeypatch.setenv("OPENAI_COMPAT_API_KEY", KEY)
    monkeypatch.setenv("OPENAI_COMPAT_BASE_URL", "")
    get_arena_settings.cache_clear()
    with pytest.raises(ArenaError, match="OPENAI_COMPAT_BASE_URL"):
        get_client("judge")
