"""Gemini provider: wraps the base project's `get_llm()` (LangChain chat model).

Tool-call convention (LLMMessage has no tool_calls field; reused by later providers): an assistant message whose
content is json.dumps({"__tool_calls__": [{"id", "name", "arguments"}, ...]}) is a tool request and becomes
AIMessage(content="", tool_calls=[{"name", "args", "id"}]); a role="tool" message carries the result with the same
tool_call_id and becomes ToolMessage(tool_call_id=id). Any other assistant content is plain text.
"""

from __future__ import annotations

import json
from typing import Any

from agentbase.arena._base_compat import get_llm
from agentbase.arena._base_compat import settings as base_settings
from agentbase.arena.contracts import ToolCall
from agentbase.arena.llm.base import LLMMessage, LLMRequest, LLMResponse


def _parse_tool_calls(content: str) -> list[dict[str, Any]] | None:
    if not content.startswith("{") or "__tool_calls__" not in content:
        return None
    try:
        calls = json.loads(content).get("__tool_calls__")
    except (ValueError, AttributeError):
        return None
    if not isinstance(calls, list) or not all(isinstance(c, dict) and c.get("name") for c in calls):
        return None
    return [{"name": c["name"], "args": c.get("arguments") or {}, "id": str(c.get("id") or "")} for c in calls]


def _to_langchain(messages: list[LLMMessage], json_schema: dict[str, Any] | None) -> list[Any]:
    from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

    out: list[Any] = []
    for m in messages:
        if m.role == "system":
            out.append(SystemMessage(content=m.content))
        elif m.role == "assistant":
            calls = _parse_tool_calls(m.content)
            out.append(AIMessage(content="", tool_calls=calls) if calls else AIMessage(content=m.content))
        elif m.role == "tool":
            out.append(ToolMessage(content=m.content, tool_call_id=m.tool_call_id or "tool"))
        else:
            out.append(HumanMessage(content=m.content))
    if json_schema is not None:
        out.append(
            SystemMessage(
                content="Reply with a single JSON object only, no prose, matching this JSON Schema: "
                + json.dumps(json_schema)
            )
        )
    return out


class GeminiClient:
    provider = "gemini"

    def __init__(self, role: str, model: str):
        self.role = role
        self.model = model

    async def complete(self, req: LLMRequest) -> LLMResponse:
        chat = get_llm(model=self.model, temperature=req.temperature)
        if req.tools:
            chat = chat.bind_tools(req.tools)
        response = await chat.ainvoke(_to_langchain(req.messages, req.json_schema))
        usage = getattr(response, "usage_metadata", None) or {}
        finish = str((getattr(response, "response_metadata", None) or {}).get("finish_reason", "")).upper()
        content = response.content
        if isinstance(content, list):  # content blocks
            content = "".join(b if isinstance(b, str) else b.get("text", "") for b in content)
        return LLMResponse(
            text=content or "",
            tool_calls=[
                ToolCall(name=tc["name"], arguments=tc.get("args", {}))
                for tc in (getattr(response, "tool_calls", None) or [])
            ],
            input_tokens=int(usage.get("input_tokens", 0)),
            output_tokens=int(usage.get("output_tokens", 0)),
            refused=finish in {"SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST"},
            provider=self.provider,
            model=self.model,
        )

    async def embed(self, texts: list[str]) -> list[list[float]]:
        from langchain_google_genai import GoogleGenerativeAIEmbeddings

        embedder = GoogleGenerativeAIEmbeddings(
            model=base_settings.agent_embedding_model, google_api_key=base_settings.gemini_api_key
        )
        return await embedder.aembed_documents(texts)
