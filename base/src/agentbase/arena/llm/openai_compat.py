"""OpenAI-compatible provider (Sarvam, DeepSeek, ...): POST {base_url}/chat/completions and /embeddings.

Everything provider-specific comes from settings: base URL, key, auth header name and scheme (an empty scheme sends
the raw key, as Sarvam's `api-subscription-key` header expects), the per-role model and the per-role extra JSON body.
All requests go through the sandboxed client, so the host must be in ARENA_LLM_HOSTS or the call raises EgressBlocked.
The key and the auth header value are never logged, returned or placed in an error message.

Tool-call convention (same as the Gemini client): an assistant message whose content is
json.dumps({"__tool_calls__": [{"id", "name", "arguments"}, ...]}) becomes an OpenAI assistant message with
`tool_calls` and null content; a role="tool" message becomes {"role": "tool", "tool_call_id": id}.

JSON output: `response_format` json_schema first; on HTTP 400 json_object; on a second 400 plain text with a system
instruction carrying the schema. The mode that worked is remembered per client instance, so a provider that rejects
json_schema costs one extra call once, not one per request.
"""

from __future__ import annotations

import json
import logging
from typing import Any

import httpx

from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import ToolCall
from agentbase.arena.errors import ArenaError
from agentbase.arena.llm.base import LLMMessage, LLMRequest, LLMResponse
from agentbase.arena.sandbox.transport import Allowlist, get_sandboxed_client

log = logging.getLogger(__name__)

_PROTECTED = {"model", "messages", "tools", "stream", "response_format"}
_MODES = ("json_schema", "json_object", "plain")


def _parse_tool_requests(content: str) -> list[dict[str, Any]] | None:
    if not content.startswith("{") or "__tool_calls__" not in content:
        return None
    try:
        calls = json.loads(content).get("__tool_calls__")
    except (ValueError, AttributeError):
        return None
    if not isinstance(calls, list) or not all(isinstance(c, dict) and c.get("name") for c in calls):
        return None
    return calls


def _to_openai_messages(messages: list[LLMMessage], extra_system: str | None = None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for m in messages:
        if m.role == "assistant":
            calls = _parse_tool_requests(m.content)
            if calls:
                out.append(
                    {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": str(c.get("id") or f"call_{i}"),
                                "type": "function",
                                "function": {
                                    "name": c["name"],
                                    "arguments": json.dumps(c.get("arguments") or {}),
                                },
                            }
                            for i, c in enumerate(calls)
                        ],
                    }
                )
            else:
                out.append({"role": "assistant", "content": m.content})
        elif m.role == "tool":
            out.append({"role": "tool", "tool_call_id": m.tool_call_id or "tool", "content": m.content})
        else:
            out.append({"role": m.role, "content": m.content})
    if extra_system:
        out.append({"role": "system", "content": extra_system})
    return out


def _to_openai_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Accept already-wrapped OpenAI tools or bare {name, description, parameters} specs."""
    out = []
    for t in tools:
        if t.get("type") == "function" and "function" in t:
            out.append(t)
        else:
            out.append({"type": "function", "function": t})
    return out


def _schema_instruction(schema: dict[str, Any]) -> str:
    return "Reply with a single JSON object only, no prose, matching this JSON Schema: " + json.dumps(schema)


def extract_json(text: str) -> str:
    """First JSON object in plain model text (fences, prose skipped); the text unchanged if none."""
    decoder = json.JSONDecoder()
    for i, ch in enumerate(text):
        if ch == "{":
            try:
                obj, end = decoder.raw_decode(text, i)
            except ValueError:
                continue
            if isinstance(obj, dict):
                return text[i : i + end - i]
    return text


class OpenAICompatClient:
    provider = "openai_compat"

    def __init__(
        self,
        role: str,
        model: str,
        *,
        allowlist: Allowlist | None = None,
        inner: httpx.AsyncBaseTransport | None = None,
    ):
        self.role = role
        self.model = model
        self._allowlist = allowlist
        self._inner = inner
        self._mode_idx = 0  # index into _MODES; only moves forward after an HTTP 400

    # -- request plumbing -------------------------------------------------------------------------------------
    def _headers(self) -> dict[str, str]:
        s = get_arena_settings()
        name, value = s.role_auth_header(self.role, s.role_api_key(self.role))
        return {name: value, "Content-Type": "application/json"}

    def _url(self, path: str) -> str:
        return get_arena_settings().role_base_url(self.role).rstrip("/") + path

    async def _post(self, path: str, body: dict[str, Any]) -> httpx.Response:
        client = get_sandboxed_client(
            get_arena_settings().role_timeout_s(self.role), allowlist=self._allowlist, inner=self._inner
        )
        try:
            async with client:
                return await client.post(self._url(path), json=body, headers=self._headers())
        except httpx.HTTPError as e:  # EgressBlocked is an ArenaError and passes through untouched
            raise ArenaError(f"openai_compat request to {path} failed: {type(e).__name__}") from None

    @staticmethod
    def _fail(resp: httpx.Response, path: str) -> ArenaError:
        return ArenaError(f"openai_compat {path} returned HTTP {resp.status_code}")

    # -- LLMClient --------------------------------------------------------------------------------------------
    def _body(self, req: LLMRequest, mode: str) -> dict[str, Any]:
        s = get_arena_settings()
        schema = req.json_schema
        extra_sys = _schema_instruction(schema) if schema is not None and mode == "plain" else None
        body: dict[str, Any] = {
            "temperature": req.temperature,
            "max_tokens": req.max_output_tokens,
        }
        if req.seed is not None:
            body["seed"] = req.seed
        try:
            extra = s.role_extra_body(req.role)
        except ValueError as e:
            raise ArenaError(f"invalid extra JSON for role {req.role!r}: {e}") from None
        body.update({k: v for k, v in extra.items() if k not in _PROTECTED})
        body["model"] = self.model
        body["messages"] = _to_openai_messages(req.messages, extra_sys)
        if req.tools:
            body["tools"] = _to_openai_tools(req.tools)
        if schema is not None and mode == "json_schema":
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "response", "schema": schema},
            }
        elif schema is not None and mode == "json_object":
            body["response_format"] = {"type": "json_object"}
            body["messages"].append({"role": "system", "content": _schema_instruction(schema)})
        return body

    async def complete(self, req: LLMRequest) -> LLMResponse:
        if req.json_schema is None:
            resp = await self._post("/chat/completions", self._body(req, "plain"))
        else:
            while True:
                mode = _MODES[self._mode_idx]
                resp = await self._post("/chat/completions", self._body(req, mode))
                if resp.status_code == 400 and self._mode_idx < len(_MODES) - 1:
                    self._mode_idx += 1
                    continue
                break
        if resp.status_code >= 400:
            raise self._fail(resp, "/chat/completions")
        out = self._parse(resp)
        if req.json_schema is not None and _MODES[self._mode_idx] == "plain":
            out = out.model_copy(update={"text": extract_json(out.text)})
        return out

    def _parse(self, resp: httpx.Response) -> LLMResponse:
        try:
            data = resp.json()
            choice = data["choices"][0]
            message = choice.get("message") or {}
            calls = []
            for tc in message.get("tool_calls") or []:
                fn = tc["function"]
                raw = fn.get("arguments")
                args = json.loads(raw) if isinstance(raw, str) and raw.strip() else (raw or {})
                if not isinstance(args, dict):
                    raise ValueError("tool arguments are not an object")
                calls.append(ToolCall(name=fn["name"], arguments=args))
            usage = data.get("usage") or {}
            return LLMResponse(
                text=message.get("content") or "",
                tool_calls=calls,
                input_tokens=int(usage.get("prompt_tokens") or 0),
                output_tokens=int(usage.get("completion_tokens") or 0),
                refused=choice.get("finish_reason") == "content_filter",
                provider=self.provider,
                model=self.model,
            )
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            raise ArenaError("openai_compat returned a malformed /chat/completions response") from None

    async def embed(self, texts: list[str]) -> list[list[float]]:
        model = get_arena_settings().role_model("embed")
        resp = await self._post("/embeddings", {"model": model, "input": texts})
        if resp.status_code >= 400:
            raise self._fail(resp, "/embeddings")
        try:
            items = sorted(resp.json()["data"], key=lambda d: d.get("index", 0))
            return [[float(x) for x in d["embedding"]] for d in items]
        except (ValueError, KeyError, TypeError, AttributeError):
            raise ArenaError("openai_compat returned a malformed /embeddings response") from None
