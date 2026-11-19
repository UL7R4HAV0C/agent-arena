"""File response cache for temperature-0 LLM calls (WP-PL-40).

`data/llm_cache/<sha256>.json`; key = provider, model, messages, tools, schema, extra body (plus the sampling
fields that change the answer). Used only in live mode, for roles judge/patcher/agent, when temperature == 0, the
scope is not `aa:` (A/A must measure real noise) and not a replay. The file holds the response only: never the
request, key or auth header.
"""

from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path

from agentbase.arena.config import get_arena_settings
from agentbase.arena.llm.base import LLMRequest, LLMResponse

log = logging.getLogger(__name__)

CACHED_ROLES = frozenset({"judge", "patcher", "agent"})
BYPASS_SCOPE_PREFIXES = ("aa:", "replay:", "regression:")


def cache_dir() -> Path:
    return Path(get_arena_settings().arena_data_dir) / "llm_cache"


def enabled_for(req: LLMRequest) -> bool:
    s = get_arena_settings()
    if s.arena_llm_mode != "live" or s.arena_llm_cache != "on":
        return False
    return (
        req.role in CACHED_ROLES
        and req.temperature == 0
        and not req.scope_id.startswith(BYPASS_SCOPE_PREFIXES)
    )


def cache_key(req: LLMRequest, provider: str, model: str) -> str:
    s = get_arena_settings()
    extra = [getattr(s, f"llm_role_{req.role}_{k}", "") for k in ("extra_body", "extra_json")]
    payload = {
        "provider": provider,
        "model": model,
        "messages": [m.model_dump() for m in req.messages],
        "tools": req.tools,
        "schema": req.json_schema,
        "extra": extra,
        "max_output_tokens": req.max_output_tokens,
        "seed": req.seed,
    }
    blob = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()


def get(key: str) -> LLMResponse | None:
    path = cache_dir() / f"{key}.json"
    try:
        return LLMResponse.model_validate_json(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except Exception:  # a corrupt entry is a miss
        log.warning("unreadable llm cache entry %s", path.name)
        return None


def put(key: str, resp: LLMResponse) -> None:
    try:
        d = cache_dir()
        d.mkdir(parents=True, exist_ok=True)
        tmp = d / f"{key}.json.tmp"
        tmp.write_text(resp.model_dump_json(), encoding="utf-8")
        tmp.replace(d / f"{key}.json")
    except OSError:
        log.warning("could not write llm cache entry")
