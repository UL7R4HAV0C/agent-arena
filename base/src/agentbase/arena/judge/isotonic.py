"""Optional isotonic confidence mapping: judge confidence -> probability the pass/fail call matches the human label.

Fitted on the calibrate split only (never holdout), stored in arena_kv["isotonic:<judge_config_hash>"].
The mapping touches the confidence number and nothing else: passed, findings, severity and the judge config hash
are never read or written here. Heavy imports (judge, calibration) are lazy because judge.py imports this module.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import numpy as np

from agentbase.arena.db import repo
from agentbase.arena.errors import ArenaError

KV_PREFIX = "isotonic:"
ECE_BINS = 10
_CONCURRENCY = 4

__all__ = [
    "IsotonicError",
    "apply_isotonic",
    "expected_calibration_error",
    "fit_from_pairs",
    "fit_isotonic",
    "kv_key",
    "load_mapping",
]


class IsotonicError(ArenaError):
    """The isotonic fit input or a stored mapping is invalid."""


def kv_key(judge_config_hash: str) -> str:
    return f"{KV_PREFIX}{judge_config_hash}"


def expected_calibration_error(confidences: list[float], correct: list[int], bins: int = ECE_BINS) -> float:
    """Equal-width-bin ECE: sum over bins of (bin share) * |mean confidence - accuracy|."""
    if len(confidences) != len(correct):
        raise IsotonicError(f"ECE needs equal-length lists, got {len(confidences)} and {len(correct)}")
    if not confidences:
        raise IsotonicError("ECE needs at least one (confidence, correct) pair")
    n = len(confidences)
    total = 0.0
    buckets: dict[int, list[int]] = {}
    for i, c in enumerate(confidences):
        buckets.setdefault(min(bins - 1, int(min(1.0, max(0.0, c)) * bins)), []).append(i)
    for idx in buckets.values():
        conf = sum(confidences[i] for i in idx) / len(idx)
        acc = sum(correct[i] for i in idx) / len(idx)
        total += len(idx) / n * abs(conf - acc)
    return total


def _check_mapping(mapping: dict) -> tuple[list[float], list[float]]:
    try:
        xs, ys = mapping["x"], mapping["y"]
        ok = (
            isinstance(xs, list)
            and isinstance(ys, list)
            and len(xs) == len(ys) > 0
            and all(isinstance(v, int | float) and not isinstance(v, bool) for v in [*xs, *ys])
        )
    except (KeyError, TypeError):
        ok = False
    if not ok:
        raise IsotonicError("isotonic mapping must be a dict with equal-length non-empty numeric lists 'x' and 'y'")
    return [float(v) for v in xs], [float(v) for v in ys]


def apply_isotonic(confidence: float, mapping: dict | None) -> float:
    """Calibrated confidence. No mapping means the input is returned unchanged; inputs outside the fitted range clip."""
    if mapping is None:
        return confidence
    xs, ys = _check_mapping(mapping)
    return float(min(1.0, max(0.0, np.interp(confidence, xs, ys))))


def fit_from_pairs(pairs: list[tuple[float, int]]) -> dict[str, Any]:
    """Fit on (confidence, correct) pairs. Returns the mapping plus ECE before and after on the same pairs."""
    from sklearn.isotonic import IsotonicRegression

    if not pairs:
        raise IsotonicError("isotonic fit needs at least one (confidence, correct) pair")
    for c, y in pairs:
        if not 0.0 <= c <= 1.0 or y not in (0, 1):
            raise IsotonicError(
                f"invalid pair (confidence={c!r}, correct={y!r}); need 0<=confidence<=1 and correct in 0/1"
            )
    conf = [float(c) for c, _ in pairs]
    correct = [int(y) for _, y in pairs]
    iso = IsotonicRegression(y_min=0.0, y_max=1.0, out_of_bounds="clip").fit(conf, correct)
    mapping: dict[str, Any] = {
        "x": [float(v) for v in iso.X_thresholds_],
        "y": [float(v) for v in iso.y_thresholds_],
        "n": len(pairs),
    }
    mapped = [apply_isotonic(c, mapping) for c in conf]
    mapping["ece_before"] = expected_calibration_error(conf, correct)
    mapping["ece_after"] = expected_calibration_error(mapped, correct)
    return mapping


async def load_mapping(judge_config_hash: str) -> dict | None:
    """The stored mapping for this config hash, or None when none was fitted (or the stored value is unusable)."""
    raw = await repo.kv_get(kv_key(judge_config_hash))
    if raw is None:
        return None
    try:
        mapping = json.loads(raw)
        _check_mapping(mapping)
    except (json.JSONDecodeError, IsotonicError):
        return None
    return mapping


async def fit_isotonic(judge_config_hash: str) -> dict:
    """Judge the calibrate split with the current config (raw confidence), fit, store, return the fit result."""
    from agentbase.arena.config import get_arena_settings
    from agentbase.arena.data import labels_io
    from agentbase.arena.judge import judge as judge_mod
    from agentbase.arena.judge.config import current_judge_config

    k = get_arena_settings().judge_ensemble_k_eval
    cfg = await current_judge_config(k)
    if cfg.hash != judge_config_hash:
        raise IsotonicError(
            f"cannot fit isotonic mapping for judge config {judge_config_hash!r}: the current config is {cfg.hash!r}"
        )
    consensus = await labels_io.consensus_labels()
    labelled = {cid: c for cid, c in consensus.items() if c["split"] == "calibrate"}
    if not labelled:
        raise IsotonicError("no labelled conversations in the calibrate split; label and split data first")
    ids = sorted(labelled, key=str)
    sem = asyncio.Semaphore(_CONCURRENCY)

    async def one(cid):
        conv = await repo.get_conversation(cid)
        if conv is None:
            raise IsotonicError(f"labelled conversation {cid} (split 'calibrate') is missing from the database")
        async with sem:
            verdict = await judge_mod.judge_conversation(
                conv, ensemble_k=k, scope_id="isotonic:calibrate", calibrate_confidence=False
            )
        return conv, verdict

    judged = await asyncio.gather(*(one(c) for c in ids))
    pairs: list[tuple[float, int]] = []
    skipped = 0
    for conv, verdict in judged:
        if verdict.status != "ok" or verdict.passed is None:
            skipped += 1  # no pass/fail call was made, so there is nothing to be right or wrong about
            continue
        pairs.append((verdict.confidence, int(verdict.passed == labelled[conv.id]["passed"])))
    result = fit_from_pairs(pairs)
    result["judge_config_hash"] = judge_config_hash
    result["n_skipped_needs_review"] = skipped
    await repo.kv_set(kv_key(judge_config_hash), json.dumps(result))
    return result
