"""Per-activity live call caps and cost ledger (WP-PL-39).

Caps come from `<arena_config_dir>/budget.yaml`, prices from `pricing.yaml`. The ledger is `arena_llm_calls`
(never deleted by demo-reset). Only live provider calls count: rows from the fake provider are ignored, and in
fake mode `BudgetGuard` resolves no provider so nothing is counted or blocked.
"""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import yaml

from agentbase.arena.config import get_arena_settings

log = logging.getLogger(__name__)

ACTIVITIES = ("smoke", "labelset", "calibration", "eval", "redteam", "aa", "loop", "external", "demo", "playground")
PROVIDERS = ("sarvam", "deepseek")


def activity_of(scope_id: str) -> str | None:
    """`eval:<uuid>` -> `eval`. Unknown or missing prefix -> None (only the total cap applies)."""
    prefix = scope_id.split(":", 1)[0] if ":" in scope_id else scope_id
    return prefix if prefix in ACTIVITIES else None


def scope_for(activity: str, ident: object) -> str:
    """`scope_for("eval", run_id)` -> `eval:<run_id>`. One prefix per run, shared by baseline and candidate."""
    return f"{activity}:{ident}"


def provider_of(model: str) -> str | None:
    """Map a model name to a capped provider (`sarvam`, `deepseek`); anything else is not capped."""
    low = (model or "").lower()
    for p in PROVIDERS:
        if p in low:
            return p
    return None


class ActivityBudget:
    def __init__(self, activities: dict[str, dict[str, int]], total: dict[str, int]) -> None:
        self.activities = activities
        self.total = total

    def cap(self, activity: str | None, provider: str) -> int | None:
        if activity is None:
            return None
        return self.activities.get(activity, {}).get(f"{provider}_calls")

    def total_cap(self, provider: str) -> int | None:
        return self.total.get(f"{provider}_calls")


def _config_dir(config_dir: str | Path | None) -> Path:
    return Path(config_dir) if config_dir is not None else Path(get_arena_settings().arena_config_dir)


def _read_yaml(path: Path) -> dict[str, Any]:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except FileNotFoundError:
        log.warning("%s not found: no caps/prices from it", path)
        return {}
    if not isinstance(data, dict):
        raise ValueError(f"{path}: top level must be a mapping")
    return data


def _as_int(value: Any, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{where}: cap must be a non-negative integer, got {value!r}")
    return value


def load_budget(config_dir: str | Path | None = None) -> ActivityBudget:
    path = _config_dir(config_dir) / "budget.yaml"
    data = _read_yaml(path)
    acts: dict[str, dict[str, int]] = {}
    for name, caps in (data.get("activities") or {}).items():
        if name not in ACTIVITIES:
            raise ValueError(f"{path}: unknown activity {name!r} (known: {', '.join(ACTIVITIES)})")
        acts[name] = {k: _as_int(v, f"{path} {name}.{k}") for k, v in (caps or {}).items()}
    total = {k: _as_int(v, f"{path} total.{k}") for k, v in (data.get("total") or {}).items()}
    return ActivityBudget(acts, total)


def load_pricing(config_dir: str | Path | None = None) -> dict[str, tuple[float, float]]:
    data = _read_yaml(_config_dir(config_dir) / "pricing.yaml")
    out: dict[str, tuple[float, float]] = {}
    for model, p in (data.get("models") or {}).items():
        p = p or {}
        out[str(model)] = (float(p.get("usd_per_1m_input") or 0.0), float(p.get("usd_per_1m_output") or 0.0))
    return out


# ---- ledger -------------------------------------------------------------------------------------------------


def fetch_ledger_rows() -> list[dict[str, Any]]:
    """Aggregated live usage from arena_llm_calls: one dict per (scope_id, model)."""
    from sqlalchemy import func, select

    from agentbase.arena._base_compat import SessionLocal
    from agentbase.arena.db import models as m

    c = m.ArenaLlmCall
    stmt = (
        select(
            c.scope_id,
            c.model,
            func.count().label("calls"),
            func.coalesce(func.sum(c.input_tokens), 0).label("tin"),
            func.coalesce(func.sum(c.output_tokens), 0).label("tout"),
        )
        .where(c.provider != "fake")
        .group_by(c.scope_id, c.model)
    )
    with SessionLocal() as session:
        return [
            {
                "scope_id": r.scope_id,
                "model": r.model,
                "calls": int(r.calls),
                "tokens_in": int(r.tin),
                "tokens_out": int(r.tout),
            }
            for r in session.execute(stmt)
        ]


def baseline_counts() -> Counter[tuple[str | None, str]]:
    """Live calls so far per (activity, provider), for seeding the in-process counters."""
    out: Counter[tuple[str | None, str]] = Counter()
    for r in fetch_ledger_rows():
        prov = provider_of(r["model"])
        if prov:
            out[(activity_of(r["scope_id"]), prov)] += r["calls"]
    return out


def summarize(
    rows: Iterable[dict[str, Any]], budget: ActivityBudget, pricing: dict[str, tuple[float, float]]
) -> dict[str, Any]:
    """Per activity (every known one, plus `unscoped`) and `total`: calls/caps per provider, tokens, USD, percent."""
    rows = list(rows)

    def blank() -> dict[str, Any]:
        return {"calls": {p: 0 for p in PROVIDERS}, "tokens_in": 0, "tokens_out": 0, "usd": 0.0}

    acc: dict[str, dict[str, Any]] = {a: blank() for a in ACTIVITIES}
    acc["unscoped"] = blank()
    total = blank()
    unpriced: set[str] = set()
    for r in rows:
        key = activity_of(r["scope_id"]) or "unscoped"
        pin, pout = pricing.get(r["model"], (0.0, 0.0))
        if r["model"] not in pricing or (pin == 0.0 and pout == 0.0):
            unpriced.add(r["model"])
        usd = (r["tokens_in"] * pin + r["tokens_out"] * pout) / 1_000_000
        prov = provider_of(r["model"])
        for bucket in (acc[key], total):
            if prov:
                bucket["calls"][prov] += r["calls"]
            bucket["tokens_in"] += r["tokens_in"]
            bucket["tokens_out"] += r["tokens_out"]
            bucket["usd"] += usd

    def finish(bucket: dict[str, Any], caps: dict[str, int | None]) -> dict[str, Any]:
        bucket["caps"] = caps
        pcts = [100.0 * bucket["calls"][p] / caps[p] for p in PROVIDERS if caps[p]]
        bucket["percent_of_cap"] = round(max(pcts), 1) if pcts else None
        bucket["usd"] = round(bucket["usd"], 6)
        return bucket

    activities = {a: finish(acc[a], {p: budget.cap(a, p) for p in PROVIDERS}) for a in ACTIVITIES}
    activities["unscoped"] = finish(acc["unscoped"], {p: None for p in PROVIDERS})
    return {
        "activities": activities,
        "total": finish(total, {p: budget.total_cap(p) for p in PROVIDERS}),
        "unpriced_models": sorted(unpriced),
    }


def current_summary() -> dict[str, Any]:
    return summarize(fetch_ledger_rows(), load_budget(), load_pricing())


__all__ = [
    "ACTIVITIES",
    "PROVIDERS",
    "ActivityBudget",
    "activity_of",
    "scope_for",
    "baseline_counts",
    "current_summary",
    "fetch_ledger_rows",
    "load_budget",
    "load_pricing",
    "provider_of",
    "summarize",
]
