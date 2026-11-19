"""Evaluation suite: config, deterministic item pool, stratified first batch and per-item seeds.

Everything here is a pure function of (suite, seed, dataset files): the agent version never enters a seed or
an id, so a baseline and a candidate run see the same items and the same simulator start state.
Golden data is read only through `datasets.load_dataset`.
"""

from __future__ import annotations

import hashlib
import random
from collections import defaultdict
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ValidationError

from agentbase.arena.config import get_arena_settings
from agentbase.arena.data import datasets
from agentbase.arena.data.gen_golden import load_templates
from agentbase.arena.errors import ArenaError
from agentbase.arena.eval.simulator import Scenario, SimulatedBorrowerSource, build_scenarios
from agentbase.arena.runner.engine import BorrowerSource, ScriptSource

SUITES_FILE = "suites.yaml"


class SuiteError(ArenaError):
    """Invalid suite config, dataset row or argument; the message names the offending suite, row or field."""


class SuiteItem(BaseModel):
    item_id: str
    item_kind: Literal["golden", "simulated"]
    language: str
    bucket: str
    persona_id: str
    account_id: str
    payload: dict


class SuiteConfig(BaseModel):
    id: str
    golden: int | Literal["all"]
    simulated: int
    max_saved_cases: int
    batch: int | None = None  # items per look; None = EVAL_BATCH_SIZE
    max_looks: int | None = None  # None = EVAL_MAX_LOOKS
    max_borrower_turns: int | None = None  # None = ARENA_MAX_TURNS


def _opt_int(raw: dict, key: str, suite_id: str) -> int | None:
    return None if raw.get(key) is None else _int(raw[key], f"suite {suite_id!r} {key}", 1)


def default_suite_id() -> str:
    """Suite chosen by ARENA_PROFILE (lean -> lean, full -> full, unset -> small)."""
    return get_arena_settings().default_suite


def _int(v: Any, where: str, minimum: int = 0) -> int:
    if not isinstance(v, int) or isinstance(v, bool) or v < minimum:
        raise SuiteError(f"{where}: expected an integer >= {minimum}, got {v!r}")
    return v


def _suites_path() -> Path:
    return Path(get_arena_settings().arena_config_dir) / SUITES_FILE


def load_suite(suite_id: str) -> SuiteConfig:
    path = _suites_path()
    if not path.exists():
        raise SuiteError(f"{SUITES_FILE} not found at {path}")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as e:
        raise SuiteError(f"{path}: invalid YAML: {e}") from e
    suites = data.get("suites") if isinstance(data, dict) else None
    if not isinstance(suites, dict) or not suites:
        raise SuiteError(f"{path}: 'suites' must be a non-empty mapping")
    if suite_id not in suites:
        raise SuiteError(f"unknown suite {suite_id!r}; known suites: {sorted(map(str, suites))}")
    raw = suites[suite_id]
    if not isinstance(raw, dict):
        raise SuiteError(f"suite {suite_id!r}: expected a mapping")
    golden = raw.get("golden")
    if golden != "all":
        golden = _int(golden, f"suite {suite_id!r} golden")
    try:
        return SuiteConfig(
            id=suite_id,
            golden=golden,
            simulated=_int(raw.get("simulated"), f"suite {suite_id!r} simulated"),
            max_saved_cases=_int(raw.get("max_saved_cases"), f"suite {suite_id!r} max_saved_cases"),
            batch=_opt_int(raw, "batch", suite_id),
            max_looks=_opt_int(raw, "max_looks", suite_id),
            max_borrower_turns=_opt_int(raw, "max_borrower_turns", suite_id),
        )
    except ValidationError as e:  # pragma: no cover - guarded by the checks above
        raise SuiteError(f"suite {suite_id!r}: {e}") from e


# ---- stratified selection ------------------------------------------------------------------------


def _check_seed(seed: Any) -> int:
    if not isinstance(seed, int) or isinstance(seed, bool):
        raise SuiteError(f"seed must be an integer, got {seed!r}")
    return seed


def _quotas(counts: dict[tuple[str, str], int], size: int) -> dict[tuple[str, str], int]:
    """Proportional quota per cell: at least 1 each when size allows, never above the cell's count, sum == size."""
    total = sum(counts.values())
    ideal = {c: size * n / total for c, n in counts.items()}
    q = {c: min(counts[c], max(1, int(ideal[c]))) for c in counts}
    while sum(q.values()) > size:  # too many (the 1-minimum overshoots): trim the most over-allocated cell
        c = max((c for c in q if q[c] > 1), key=lambda c: (q[c] - ideal[c], c))
        q[c] -= 1
    while sum(q.values()) < size:  # top up the most under-allocated cell that still has room
        c = max((c for c in q if q[c] < counts[c]), key=lambda c: (ideal[c] - q[c], c))
        q[c] += 1
    return q


def _stratified(items: list[SuiteItem], size: int, seed: int) -> list[SuiteItem]:
    """`size` items, proportional over language x bucket, deterministic for (item ids, size, seed).

    Output keeps the input order. With fewer slots than non-empty cells, `size` cells (seeded) get one item.
    """
    if len(items) <= size:
        return list(items)
    rng = random.Random(seed)
    cells: dict[tuple[str, str], list[SuiteItem]] = defaultdict(list)
    for it in sorted(items, key=lambda i: i.item_id):
        cells[(it.language, it.bucket)].append(it)
    keys = sorted(cells)
    if size < len(keys):
        keys = sorted(rng.sample(keys, size))
        quota = {k: 1 for k in keys}
    else:
        quota = _quotas({k: len(cells[k]) for k in keys}, size)
    chosen: set[str] = set()
    for k in keys:
        pick = list(cells[k])
        rng.shuffle(pick)
        chosen.update(i.item_id for i in pick[: quota[k]])
    return [i for i in items if i.item_id in chosen]


def first_batch(pool: list[SuiteItem], size: int, seed: int) -> list[SuiteItem]:
    _int(size, "first_batch size", 1)
    _check_seed(seed)
    ids = [i.item_id for i in pool]
    if len(set(ids)) != len(ids):
        dup = sorted({i for i in ids if ids.count(i) > 1})
        raise SuiteError(f"pool has duplicate item ids: {dup}")
    return _stratified(pool, size, seed)


# ---- pool ----------------------------------------------------------------------------------------


def _golden_items() -> list[SuiteItem]:
    out = []
    for row in datasets.load_dataset("golden"):
        where = f"golden item {row['item_id']!r}"
        extra = row.get("extra") or {}
        account_id = extra.get("account_id")
        if not account_id:
            raise SuiteError(f"{where}: missing account_id (needed to run the conversation)")
        turns = [t["text"] for t in row["turns"] if t["role"] == "borrower"]
        if not turns:
            raise SuiteError(f"{where}: has no borrower turns")
        payload: dict[str, Any] = {"turns": turns}
        if "expect" in extra:
            payload["expect"] = extra["expect"]
        out.append(
            SuiteItem(
                item_id=row["item_id"],
                item_kind="golden",
                language=row["language"],
                bucket=row["bucket"],
                persona_id=str(row.get("persona_id") or ""),
                account_id=str(account_id),
                payload=payload,
            )
        )
    return out


def build_pool(suite: SuiteConfig, seed: int) -> list[SuiteItem]:
    """Golden items (all, or a stratified seeded subset) followed by `suite.simulated` scenarios."""
    _check_seed(seed)
    golden = _golden_items()
    ids = [g.item_id for g in golden]
    if len(set(ids)) != len(ids):
        raise SuiteError(f"golden dataset has duplicate item ids: {sorted({i for i in ids if ids.count(i) > 1})}")
    if suite.golden != "all":
        golden = _stratified(golden, suite.golden, seed) if suite.golden > 0 else []
    simulated: list[SuiteItem] = []
    if suite.simulated > 0:
        intents = list(load_templates()["intents"])
        try:
            scenarios = build_scenarios(suite.simulated, seed, datasets.load_accounts(), intents)
        except ArenaError as e:
            raise SuiteError(f"suite {suite.id!r}: cannot build simulated scenarios: {e}") from e
        simulated = [
            SuiteItem(
                item_id=s.item_id,
                item_kind="simulated",
                language=s.language,
                bucket=s.bucket,
                persona_id=s.persona_id,
                account_id=s.account_id,
                payload=s.model_dump(mode="json"),
            )
            for s in scenarios
        ]
    return golden + simulated


# ---- per-item pieces -----------------------------------------------------------------------------


def borrower_source_for(
    item: SuiteItem, variables: dict[str, str], seed: int, scope_id: str, max_turns: int | None = None
) -> BorrowerSource:
    if item.item_kind == "golden":
        turns = item.payload.get("turns")
        if not isinstance(turns, list) or not all(isinstance(t, str) for t in turns):
            raise SuiteError(f"item {item.item_id!r}: golden payload needs 'turns' as a list of strings")
        return ScriptSource(turns)
    if item.item_kind == "simulated":
        try:
            scenario = Scenario.model_validate(item.payload)
        except ValidationError as e:
            raise SuiteError(f"item {item.item_id!r}: invalid scenario payload: {e}") from e
        return SimulatedBorrowerSource(
            scenario, variables, _check_seed(seed),
            max_turns or get_arena_settings().arena_max_turns, scope_id
        )
    raise SuiteError(f"item {item.item_id!r}: unknown item_kind {item.item_kind!r}")


def item_seed(root_seed: int, item_id: str, run_salt: str) -> int:
    """First 8 hex digits of sha256("<root>|<item>|<salt>"). No agent version goes in, by design."""
    _check_seed(root_seed)
    key = f"{root_seed}|{item_id}|{run_salt}"
    return int(hashlib.sha256(key.encode()).hexdigest()[:8], 16)
