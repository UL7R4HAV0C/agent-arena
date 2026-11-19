"""Per-segment regression tests on the pass indicator, with Holm family-wise correction.

One family covers every segment (language, bucket, persona together) that has enough pairs. A segment is
flagged only on the Holm-adjusted p-value (BH is reported for information, never used to flag).
"""

from __future__ import annotations

import hashlib
from uuid import UUID

import numpy as np

from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import SegmentResult
from agentbase.arena.errors import ArenaError
from agentbase.arena.eval.stats import PairedItem, paired_bootstrap, paired_permutation_p

_DIMENSIONS = ("language", "bucket", "persona")
_ALPHA = 0.05


def _check_p(p: list[float]) -> list[float]:
    for i, v in enumerate(p):
        if not 0.0 <= v <= 1.0 or v != v:
            raise ArenaError(f"p-value at index {i} must be within [0, 1] (got {v!r})")
    return list(p)


def holm(p: list[float]) -> list[float]:
    """Holm step-down adjusted p-values, monotone, capped at 1, in the input order."""
    ps = _check_p(p)
    m = len(ps)
    order = sorted(range(m), key=lambda i: ps[i])
    out = [1.0] * m
    running = 0.0
    for rank, i in enumerate(order):
        running = max(running, min(1.0, (m - rank) * ps[i]))
        out[i] = running
    return out


def benjamini_hochberg(p: list[float]) -> list[float]:
    """Benjamini-Hochberg adjusted p-values (q-values), monotone, capped at 1, in the input order."""
    ps = _check_p(p)
    m = len(ps)
    order = sorted(range(m), key=lambda i: ps[i], reverse=True)
    out = [1.0] * m
    running = 1.0
    for pos, i in enumerate(order):
        rank = m - pos  # 1-based rank in ascending order
        running = min(running, ps[i] * m / rank)
        out[i] = min(1.0, running)
    return out


def _segment_seed(seed: int, dimension: str, value: str) -> int:
    digest = hashlib.sha256(f"{dimension}={value}".encode()).digest()
    return seed + int.from_bytes(digest[:4], "big")


def _dim_value(item: PairedItem, dimension: str) -> str:
    return item.persona_id if dimension == "persona" else getattr(item, dimension)


def segment_results(items: list[PairedItem], eval_run_id: UUID, *, seed: int) -> list[SegmentResult]:
    s = get_arena_settings()
    groups: dict[tuple[str, str], list[PairedItem]] = {}
    for dim in _DIMENSIONS:
        for it in items:
            groups.setdefault((dim, _dim_value(it, dim)), []).append(it)
    keys = sorted(groups)
    raw: list[dict] = []
    for dim, val in keys:
        grp = groups[(dim, val)]
        base = np.array([float(i.baseline_passed) for i in grp])
        cand = np.array([float(i.candidate_passed) for i in grp])
        diffs = cand - base
        sseed = _segment_seed(seed, dim, val)
        delta, lo, hi = paired_bootstrap(diffs, b=s.bootstrap_b, level=s.eval_ci_level, seed=sseed)
        p = paired_permutation_p(diffs, n=s.permutation_n, seed=sseed)
        raw.append(
            dict(dimension=dim, value=val, n_pairs=len(grp), baseline_pass_rate=float(base.mean()),
                 candidate_pass_rate=float(cand.mean()), delta=delta, ci_low=lo, ci_high=hi, p_raw=p)
        )  # fmt: skip
    family = [i for i, r in enumerate(raw) if r["n_pairs"] >= s.segment_min_pairs]
    p_holm = [1.0] * len(raw)
    p_bh = [1.0] * len(raw)
    if family:
        fam_p = [raw[i]["p_raw"] for i in family]
        for i, h, b in zip(family, holm(fam_p), benjamini_hochberg(fam_p), strict=True):
            p_holm[i], p_bh[i] = h, b
    results = []
    for i, r in enumerate(raw):
        met = r["delta"] <= -s.segment_min_delta
        flagged = p_holm[i] < _ALPHA and met and r["n_pairs"] >= s.segment_min_pairs
        results.append(
            SegmentResult(eval_run_id=eval_run_id, p_holm=p_holm[i], p_bh=p_bh[i],
                          min_effect_met=met, flagged_regression=flagged, **r)
        )  # fmt: skip
    return results


def undecided_segments(
    results: list[SegmentResult], remaining: dict[tuple[str, str], int] | None = None
) -> list[tuple[str, str]]:
    """Segments that still need data. `remaining` maps (dimension, value) to the unsampled pool items left;
    a segment with none left cannot get more data, so it stops counting as undecided (None = unknown)."""
    s = get_arena_settings()
    return [
        (r.dimension, r.value)
        for r in results
        if (remaining is None or remaining.get((r.dimension, r.value), 0) > 0)
        and (r.n_pairs < s.segment_min_pairs or (not r.flagged_regression and r.ci_low < -s.segment_min_delta))
    ]
