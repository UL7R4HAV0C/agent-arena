"""Judge configuration: a content hash over everything that can change a verdict, stored in arena_judge_configs.

hash = sha256 over (provider, model, judge prompt file hash, rules hash, patterns hash, ensemble k). Any change
produces a new hash that has no calibration, so a frozen (calibrated) judge cannot drift silently.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from pydantic import BaseModel
from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from agentbase.arena.config import get_arena_settings
from agentbase.arena.data.datasets import load_patterns, load_rules
from agentbase.arena.db import models as m
from agentbase.arena.db import repo
from agentbase.arena.errors import ArenaError
from agentbase.arena.prompts.loader import get_prompt_loader

JUDGE_PROMPT = "judge/system.md"
RETRY_PROMPT = "judge/retry.md"


class JudgeError(ArenaError):
    """Invalid input or configuration for the judge."""


class JudgeConfig(BaseModel):
    hash: str
    provider: str
    model: str
    prompt_hash: str
    rules_hash: str
    patterns_hash: str
    ensemble_k: int
    frozen: bool = False


def _digest(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str)
    return "sha256:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()


def rules_hash(rules: dict) -> str:
    """Hash of the rules content; the derived `by_id` index is excluded."""
    return _digest({k: v for k, v in rules.items() if k != "by_id"})


def patterns_hash(patterns: dict) -> str:
    return _digest(patterns)


def _provider_model() -> tuple[str, str]:
    s = get_arena_settings()
    if s.arena_llm_mode == "fake":
        from agentbase.arena.llm.fake import FakeLLM

        return FakeLLM.provider, FakeLLM.model
    return s.role_provider("judge"), s.role_model("judge")


def compute_judge_config(ensemble_k: int, rules: dict | None = None, patterns: dict | None = None) -> JudgeConfig:
    if not isinstance(ensemble_k, int) or isinstance(ensemble_k, bool) or ensemble_k < 1:
        raise JudgeError(f"ensemble_k must be an integer >= 1, got {ensemble_k!r}")
    provider, model = _provider_model()
    loader = get_prompt_loader()
    # the retry prompt is model-facing too, so it is part of the hashed prompt set
    prompt_hash = _digest([loader.source_hash(JUDGE_PROMPT), loader.source_hash(RETRY_PROMPT)])
    r_hash = rules_hash(rules if rules is not None else load_rules())
    p_hash = patterns_hash(patterns if patterns is not None else load_patterns())
    h = _digest(
        {
            "provider": provider,
            "model": model,
            "prompt_hash": prompt_hash,
            "rules_hash": r_hash,
            "patterns_hash": p_hash,
            "ensemble_k": ensemble_k,
        }
    )
    return JudgeConfig(
        hash=h,
        provider=provider,
        model=model,
        prompt_hash=prompt_hash,
        rules_hash=r_hash,
        patterns_hash=p_hash,
        ensemble_k=ensemble_k,
    )


async def current_judge_config(ensemble_k: int, rules: dict | None = None, patterns: dict | None = None) -> JudgeConfig:
    """Compute the hash for the current files and settings and register it (idempotent, race-safe)."""
    cfg = compute_judge_config(ensemble_k, rules, patterns)

    def fn(s):
        stmt = (
            pg_insert(m.ArenaJudgeConfig)
            .values(
                hash=cfg.hash,
                provider=cfg.provider,
                model=cfg.model,
                prompt_hash=cfg.prompt_hash,
                rules_hash=cfg.rules_hash,
                ensemble_k=cfg.ensemble_k,
                frozen=False,
                config={"patterns_hash": cfg.patterns_hash},
            )
            .on_conflict_do_nothing(index_elements=["hash"])
        )
        s.execute(stmt)
        row = s.get(m.ArenaJudgeConfig, cfg.hash)
        return bool(row.frozen) if row is not None else False

    frozen = await repo._run(fn)
    return cfg.model_copy(update={"frozen": frozen})


async def freeze_judge_config(hash: str) -> None:
    def fn(s):
        res = s.execute(update(m.ArenaJudgeConfig).where(m.ArenaJudgeConfig.hash == hash).values(frozen=True))
        return res.rowcount

    if not await repo._run(fn):
        raise JudgeError(f"cannot freeze unknown judge config {hash!r}")
