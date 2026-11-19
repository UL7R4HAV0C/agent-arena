"""A/A test: how often does the gate call two runs of the SAME version different?

Flow of `run_aa("v0", n=3)` in the default "independent" mode:
  1. For i in 0..2: create an eval run of v0 against v0 (cache off, run_salt "aa-<i>-a"), execute it with the
     real adaptive decision rule (`sequential.execute_eval_run`).
  2. Comparison i is a false regression when its pass_rate verdict is "regressed" or any segment result is
     flagged; a false improvement when the pass_rate verdict is "improved".
  3. rate = false_regressions / n_comparisons, with a Wilson interval; target_met = rate <= 0.05.
  4. The result is stored as JSON in arena_kv["aa:v0"] and served by GET /eval/aa?version=v0.

"replicate_pairs" mode (`replicates=R`): the suite is run R times (salts "aa-rep-<j>"), then every pair of
replicates (R x (R - 1) / 2 comparisons) goes through `compare`, `segment_results` and the same rule. These
comparisons share replicates, so they are NOT independent; the mode is stated in the result.

Salt note: the baseline side uses run_salt "aa-<i>-a" and the candidate side its own "aa-<i>-b", so the two
sides get different item seeds. Scope ids of A/A runs are prefixed "aa:".
"""

from __future__ import annotations

import json
import math
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import SegmentResult
from agentbase.arena.db import models as m
from agentbase.arena.db import repo
from agentbase.arena.errors import ArenaError
from agentbase.arena.eval import pipeline, sequential
from agentbase.arena.eval.segments import segment_results
from agentbase.arena.eval.stats import PairedItem, compare
from agentbase.arena.eval.suite import default_suite_id

TARGET_RATE = 0.05
MAX_COMPARISONS = 100  # hard cap: every independent comparison is a full eval run (live LLM calls)
MAX_REPLICATES = 14  # 91 pair comparisons; each replicate is a full eval run
_Z95 = 1.959963984540054


class AAError(ArenaError):
    """Invalid A/A arguments or a run that did not complete; the message names the offending value."""


class AAResult(BaseModel):
    version: str
    suite_id: str
    mode: Literal["independent", "replicate_pairs"]
    n_comparisons: int
    false_regressions: int
    false_improvements: int
    rate: float
    rate_ci_low: float
    rate_ci_high: float
    verdict_counts: dict[str, int]
    at: datetime
    target_met: bool


def kv_key(version: str) -> str:
    return f"aa:{version}"


def wilson(k: int, n: int, z: float = _Z95) -> tuple[float, float]:
    """Wilson score interval for k successes in n trials."""
    if n < 1 or not 0 <= k <= n:
        raise AAError(f"wilson needs 0 <= k <= n and n >= 1 (got k={k}, n={n})")
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    lo, hi = centre - half, centre + half
    return (0.0 if k == 0 else max(0.0, lo)), (1.0 if k == n else min(1.0, hi))


def is_false_regression(pass_rate_verdict: str, segments: list[SegmentResult]) -> bool:
    """The gate's rule for "regressed": pass_rate verdict regressed or any segment flagged."""
    return pass_rate_verdict == "regressed" or any(s.flagged_regression for s in segments)


def _check_args(version: str, n: int, replicates: int | None) -> None:
    if not isinstance(version, str) or not version:
        raise AAError(f"version must be a non-empty string, got {version!r}")
    if not isinstance(n, int) or isinstance(n, bool) or not 1 <= n <= MAX_COMPARISONS:
        raise AAError(f"n must be an integer between 1 and {MAX_COMPARISONS}, got {n!r}")
    if replicates is not None and (
        not isinstance(replicates, int) or isinstance(replicates, bool) or not 2 <= replicates <= MAX_REPLICATES
    ):
        raise AAError(f"replicates must be an integer between 2 and {MAX_REPLICATES}, got {replicates!r}")


async def _stored_segments(eval_run_id) -> list[SegmentResult]:
    def fn(s: Session) -> list[SegmentResult]:
        rows = s.scalars(select(m.ArenaSegmentResult).where(m.ArenaSegmentResult.eval_run_id == eval_run_id))
        return [
            SegmentResult(
                eval_run_id=r.eval_run_id, dimension=r.dimension, value=r.value, n_pairs=r.n_pairs,
                baseline_pass_rate=r.baseline_pass_rate, candidate_pass_rate=r.candidate_pass_rate,
                delta=r.delta, ci_low=r.ci_low, ci_high=r.ci_high, p_raw=r.p_raw, p_holm=r.p_holm,
                p_bh=r.p_bh, min_effect_met=r.min_effect_met, flagged_regression=r.flagged_regression,
            )
            for r in rows
        ]  # fmt: skip

    return await repo._run(fn)


async def _run_one(version: str, suite_id: str, seed: int | None, salt: str, k: int, candidate_salt: str | None = None):
    run = await pipeline.create_eval_run(
        version, version, suite_id, seed, None, run_salt=salt, use_baseline_cache=False, ensemble_k=k,
        candidate_salt=candidate_salt,
    )
    final = await sequential.execute_eval_run(run.id)
    if final.status != "completed":
        raise AAError(f"A/A run {final.id} (salt {salt!r}) ended with status {final.status!r}, not completed")
    return final


def _summarise(version: str, suite_id: str, mode: str, flags: list[bool], verdicts: list[str]) -> AAResult:
    n = len(flags)
    false_reg = sum(flags)
    lo, hi = wilson(false_reg, n)
    rate = false_reg / n
    counts: dict[str, int] = {}
    for v in verdicts:
        counts[v] = counts.get(v, 0) + 1
    return AAResult(
        version=version, suite_id=suite_id, mode=mode,  # type: ignore[arg-type]
        n_comparisons=n, false_regressions=false_reg, false_improvements=counts.get("improved", 0),
        rate=rate, rate_ci_low=lo, rate_ci_high=hi, verdict_counts=counts, at=datetime.now(UTC),
        target_met=rate <= TARGET_RATE,
    )  # fmt: skip


async def run_aa(
    version: str,
    n: int = 20,
    suite_id: str | None = None,
    replicates: int | None = None,
    seed: int | None = None,
    *,
    ensemble_k: int = 1,
) -> AAResult:
    """Run the A/A test and store it under arena_kv["aa:<version>"]. `ensemble_k` defaults to 1 (cheap)."""
    _check_args(version, n, replicates)
    suite_id = suite_id or default_suite_id()
    flags: list[bool] = []
    verdicts: list[str] = []
    if replicates is None:
        mode = "independent"
        for i in range(n):
            final = await _run_one(version, suite_id, seed, f"aa-{i}-a", ensemble_k, f"aa-{i}-b")
            pr = next((o for o in final.overall if o.metric == "pass_rate"), None)
            verdict = pr.verdict if pr is not None else "inconclusive"
            flags.append(is_false_regression(verdict, await _stored_segments(final.id)))
            verdicts.append(verdict)
    else:
        mode = "replicate_pairs"
        root = get_arena_settings().arena_seed if seed is None else seed
        reps: list[tuple] = []  # (run id, {item_id: PairedItem}) one per replicate
        for j in range(replicates):
            final = await _run_one(version, suite_id, seed, f"aa-rep-{j}", ensemble_k)
            items, _ = await pipeline.paired_items(final.id)
            reps.append((final.id, {it.item_id: it for it in items}))
        for a in range(replicates):
            for b in range(a + 1, replicates):
                common = sorted(set(reps[a][1]) & set(reps[b][1]))
                if not common:
                    raise AAError(f"replicates {a} and {b} share no judged items; cannot compare them")
                pairs = [_pair(reps[a][1][i], reps[b][1][i]) for i in common]
                cmp = compare("pass_rate", pairs, seed=root)
                segs = segment_results(pairs, reps[a][0], seed=root)
                flags.append(is_false_regression(cmp.verdict, segs))
                verdicts.append(cmp.verdict)
    result = _summarise(version, suite_id, mode, flags, verdicts)
    await repo.kv_set(kv_key(version), result.model_dump_json())
    return result


def _pair(first: PairedItem, second: PairedItem) -> PairedItem:
    """Replicate `first` as baseline and `second` as candidate (both from the runs' candidate side)."""
    return PairedItem(
        item_id=first.item_id, language=first.language, bucket=first.bucket, persona_id=first.persona_id,
        baseline_passed=first.candidate_passed, candidate_passed=second.candidate_passed,
        baseline_quality=first.candidate_quality, candidate_quality=second.candidate_quality,
    )  # fmt: skip


async def load_result(version: str) -> AAResult | None:
    raw = await repo.kv_get(kv_key(version))
    if raw is None:
        return None
    try:
        return AAResult.model_validate(json.loads(raw))
    except (ValueError, TypeError) as exc:
        raise AAError(f"stored A/A result for {version!r} is not valid: {exc}") from exc
