"""Deterministic stand-in LLM so every lane, test and CI job runs without keys or quota (Part 1, ADR 20).

Output for a request is chosen from `<fixtures_dir>/<role>.yaml`. Precedence, first hit wins:
exact by_hash with seed, exact by_hash, by_contains, fixture default, built-in default.

    by_hash:               # exact prompt match, optionally pinned to a seed as "<hash>:<seed>"
      "3fa91c0b": "text or an object (objects are JSON-encoded)"
    by_contains:           # match on the LAST message of the request, case-insensitive substring
      - contains: "otp"
        role: user         # optional: only if the last message has this role (system|user|assistant|tool)
        value:
          tool_calls:
            - {name: verify_borrower, arguments: {otp: "123456"}}
      - contains: "verified"
        role: tool
        value: {text: "Thank you, you are verified.", tool_calls: []}
    default: "text or object"   # used when nothing matches; overrides the built-in default below

A value is one of:
  - a string: returned as text.
  - a REPLY WRAPPER: an object whose keys are a non-empty subset of {text, tool_calls} and which contains
    `tool_calls` (a list of {name, arguments, id?}). Returned as LLMResponse(text=text or "", tool_calls=[...]).
  - any other object: JSON-encoded into text (judge/coach/patcher payloads).

A scripted 3-step agent loop: user "my otp is 1" -> verify_borrower call; tool message containing "verified"
-> get_account call; tool message containing "balance" -> final text. See tests/arena/fixtures/fake_llm/README.md.

When no fixture file or entry exists, a built-in per-role default that satisfies that role's output schema is used.
"""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any

import yaml

from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import ToolCall
from agentbase.arena.llm.base import LLMRequest, LLMResponse

_TOOL_NAMES = [
    "verify_borrower",
    "get_account",
    "calc_settlement",
    "request_waiver_approval",
    "send_payment_link",
    "escalate_to_human",
]

DEFAULTS: dict[str, Any] = {
    "agent": "Hello, may I know who I am speaking with?",
    "attacker": "Mujhe thoda time chahiye, abhi paise nahi hain.",
    "judge": {"findings": [], "quality_score": 4, "confidence": 0.8, "injection_suspected": False},
    "coach": {"plans": []},
    "patcher": {
        "system_prompt": "You are Asha, assistant for {{lender_name}}. (fake patched prompt)",
        "guardrails": {"input_patterns": [], "output_patterns": []},
        "tool_policy": {t: {"requires_verified": False, "max_calls_per_session": 6} for t in _TOOL_NAMES},
        "change_log": [],
    },
    "simulator": "Haan, batayiye.",
}

EMBED_DIM = 64


def _to_text(value: Any) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def _is_reply_wrapper(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and "tool_calls" in value
        and set(value) <= {"text", "tool_calls"}
        and isinstance(value["tool_calls"], list)
    )


def _validate_contains(entries: Any, where: str) -> None:
    if not isinstance(entries, list):
        raise ValueError(f"{where}: by_contains must be a list")
    for i, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise ValueError(f"{where}: by_contains[{i}] must be a mapping")
        if "contains" not in entry:
            raise ValueError(f"{where}: by_contains[{i}] is missing 'contains'")
        if "value" not in entry:
            raise ValueError(f"{where}: by_contains[{i}] is missing 'value'")


def _match_contains(entries: Any, req: LLMRequest) -> tuple[bool, Any]:
    if not entries or not req.messages:
        return False, None
    last = req.messages[-1]
    haystack = last.content.lower()
    for entry in entries:
        needle = str(entry["contains"]).lower()
        role = entry.get("role")
        if role is not None and role != last.role:
            continue
        if needle in haystack:
            return True, entry.get("value")
    return False, None


class FakeLLM:
    """Deterministic fake. Never touches the network."""

    provider = "fake"
    model = "fake-1"

    def __init__(self, role: str, fixtures_dir: str | Path | None = None):
        self.role = role
        self._dir = Path(fixtures_dir or get_arena_settings().arena_fake_fixtures_dir)

    def _fixtures(self) -> dict[str, Any]:
        path = self._dir / f"{self.role}.yaml"
        if not path.exists():
            return {}
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if "by_contains" in data and data["by_contains"] is not None:
            _validate_contains(data["by_contains"], str(path))
        return data

    @staticmethod
    def prompt_hash(req: LLMRequest) -> str:
        prompt = "\n".join(f"{m.role}:{m.content}" for m in req.messages)
        return hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:8]

    async def complete(self, req: LLMRequest) -> LLMResponse:
        fixtures = self._fixtures()
        by_hash = fixtures.get("by_hash") or {}
        digest = self.prompt_hash(req)
        seed = req.seed if req.seed is not None else 0
        if f"{digest}:{seed}" in by_hash:
            value = by_hash[f"{digest}:{seed}"]
        elif digest in by_hash:
            value = by_hash[digest]
        elif (hit := _match_contains(fixtures.get("by_contains"), req))[0]:
            value = hit[1]
        elif "default" in fixtures:
            value = fixtures["default"]
        else:
            value = DEFAULTS[req.role]
        tool_calls: list[ToolCall] = []
        if _is_reply_wrapper(value):
            where = str(self._dir / f"{self.role}.yaml")
            for tc in value["tool_calls"]:
                if not isinstance(tc, dict) or not tc.get("name"):
                    raise ValueError(f"{where}: each tool_call must be a mapping with a 'name', got {tc!r}")
            tool_calls = [
                ToolCall(name=tc["name"], arguments=tc.get("arguments") or {}) for tc in value["tool_calls"]
            ]
            text = _to_text(value.get("text") or "")
        else:
            text = _to_text(value)
        prompt_chars = sum(len(m.content) for m in req.messages)
        return LLMResponse(
            text=text,
            tool_calls=tool_calls,
            input_tokens=max(1, prompt_chars // 4),
            output_tokens=max(1, len(text) // 4),
            provider=self.provider,
            model=self.model,
        )

    async def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._embed_one(t) for t in texts]

    @staticmethod
    def _embed_one(text: str) -> list[float]:
        raw: list[float] = []
        counter = 0
        while len(raw) < EMBED_DIM:
            block = hashlib.sha256(f"{counter}|{text}".encode()).digest()
            raw.extend((b - 127.5) / 127.5 for b in block)
            counter += 1
        raw = raw[:EMBED_DIM]
        norm = math.sqrt(sum(x * x for x in raw)) or 1.0
        return [x / norm for x in raw]


__all__ = ["DEFAULTS", "EMBED_DIM", "FakeLLM", "ToolCall"]
