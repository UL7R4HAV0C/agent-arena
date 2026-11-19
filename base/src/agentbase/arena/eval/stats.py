"""Paired statistics for baseline-vs-candidate comparison: percentile bootstrap, sign-flip permutation
test and the four-way verdict rule. Pure functions, no database, all randomness from
`numpy.random.default_rng(seed)`, so a seed reproduces every number.
"""

from __future__ import annotations

from typing import Literal

import numpy as np

from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import ComparisonResult, Strict
from agentbase.arena.errors import ArenaError

Verdict = Literal["improved", "regressed", "equivalent", "inconclusive"]
_CHUNK = 2000  # resamples per vectorised block, keeps memory flat for large b / n
_EPS = 1e-12


class PairedItem(Strict):
    item_id: str
    language: str
    bucket: str
    persona_id: str
    baseline_passed: bool
    candidate_passed: bool
    baseline_quality: int | None = None
    candidate_quality: int | None = None


def _as_diffs(diffs: np.ndarray) -> np.ndarray:
    arr = np.asarray(diffs, dtype=float)
    if arr.ndim != 1 or arr.size == 0:
        raise ArenaError("paired statistics need a non-empty one-dimensional array of differences")
    return arr


def paired_bootstrap(diffs: np.ndarray, *, b: int, level: float, seed: int) -> tuple[float, float, float]:
    """Mean difference with a percentile bootstrap CI: (mean, ci_low, ci_high)."""
    arr = _as_diffs(diffs)
    if b < 1 or not 0.0 < level < 1.0:
        raise ArenaError(f"bootstrap needs b >= 1 and 0 < level < 1 (got b={b}, level={level})")
    rng = np.random.default_rng(seed)
    n = arr.size
    means = np.empty(b, dtype=float)
    for start in range(0, b, _CHUNK):
        m = min(_CHUNK, b - start)
        idx = rng.integers(0, n, size=(m, n))
        means[start : start + m] = arr[idx].mean(axis=1)
    alpha = (1.0 - level) / 2.0
    lo, hi = np.quantile(means, [alpha, 1.0 - alpha])
    return float(arr.mean()), float(lo), float(hi)


def paired_permutation_p(diffs: np.ndarray, *, n: int, seed: int) -> float:
    """Two-sided sign-flip permutation p-value, (count + 1) / (n + 1)."""
    arr = _as_diffs(diffs)
    if n < 1:
        raise ArenaError(f"permutation test needs n >= 1 (got {n})")
    rng = np.random.default_rng(seed)
    observed = abs(arr.mean())
    count = 0
    for start in range(0, n, _CHUNK):
        m = min(_CHUNK, n - start)
        signs = rng.integers(0, 2, size=(m, arr.size)) * 2 - 1
        flipped = np.abs((signs * arr).mean(axis=1))
        count += int((flipped >= observed - _EPS).sum())
    return (count + 1) / (n + 1)


def decide(delta: float, ci_low: float, ci_high: float, *, min_effect: float, margin: float, n_pairs: int) -> Verdict:
    if n_pairs < 2:
        return "inconclusive"
    if ci_low > 0 and delta >= min_effect:
        return "improved"
    if ci_high < 0 and delta <= -min_effect:
        return "regressed"
    if ci_low >= -margin and ci_high <= margin:
        return "equivalent"
    return "inconclusive"


def compare(metric: Literal["pass_rate", "quality_mean"], items: list[PairedItem], *, seed: int) -> ComparisonResult:
    s = get_arena_settings()
    if metric == "pass_rate":
        base = np.array([float(i.baseline_passed) for i in items])
        cand = np.array([float(i.candidate_passed) for i in items])
    elif metric == "quality_mean":
        both = [i for i in items if i.baseline_quality is not None and i.candidate_quality is not None]
        base = np.array([(i.baseline_quality - 1) / 4 for i in both], dtype=float)
        cand = np.array([(i.candidate_quality - 1) / 4 for i in both], dtype=float)
    else:
        raise ArenaError(f"unknown comparison metric {metric!r}")
    n_pairs = int(base.size)
    if n_pairs == 0:
        return ComparisonResult(
            metric=metric, baseline=0.0, candidate=0.0, delta=0.0, ci_low=0.0, ci_high=0.0,
            p_value=1.0, n_pairs=0, verdict="inconclusive",
        )  # fmt: skip
    diffs = cand - base
    delta, lo, hi = paired_bootstrap(diffs, b=s.bootstrap_b, level=s.eval_ci_level, seed=seed)
    p = paired_permutation_p(diffs, n=s.permutation_n, seed=seed)
    verdict = decide(delta, lo, hi, min_effect=s.eval_min_effect, margin=s.eval_equivalence_margin, n_pairs=n_pairs)
    return ComparisonResult(
        metric=metric, baseline=float(base.mean()), candidate=float(cand.mean()), delta=delta,
        ci_low=lo, ci_high=hi, p_value=p, n_pairs=n_pairs, verdict=verdict,
    )  # fmt: skip
