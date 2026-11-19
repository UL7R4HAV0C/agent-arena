"""Deterministic stand-in LLM so every lane, test and CI job runs without keys or quota (Part 1, ADR 20).

Output for a request is chosen by `(role, sha256(prompt)[:8], seed)` from
`<fixtures_dir>/<role>.yaml`:

    by_hash:               # exact prompt match, optionally pinned to a seed as "<hash>:<seed>"
      "3fa91c0b": "text or an object (objects are JSON-encoded)"
    default: "text or object"   # used when nothing matches; overrides the built-in default below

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
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}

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
        elif "default" in fixtures:
            value = fixtures["default"]
        else:
            value = DEFAULTS[req.role]
        text = _to_text(value)
        prompt_chars = sum(len(m.content) for m in req.messages)
        return LLMResponse(
            text=text,
            tool_calls=[],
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
