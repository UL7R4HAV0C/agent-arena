"""Tri-state promotion gate: pass, fail or inconclusive for a candidate version, from one stored eval run.

Flow of `decide_gate("v1", baseline_version=None, eval_run_id=None)`:
  1. Resolve the run: the given id, or the newest run for (candidate, baseline). The baseline defaults to the
     promoted version of the candidate's target (another version than the candidate), else "v0". No run -> GateNotFound.
  2. For a finished run (completed or budget) fill in what is missing: failure clusters of the run and the
     saved-case replays. Both are idempotent and are skipped when their results are already stored.
  3. Fail reasons, all collected: JUDGE_UNCALIBRATED, OVERALL_REGRESSION (pass_rate verdict "regressed"),
     SEGMENT_REGRESSION (one per flagged segment), OPEN_SEVERE_CLUSTER (one per cluster), SAVED_CASE_REGRESSED
     (one per regressed saved case). Any fail reason -> status "fail", whatever else is undecided.
  4. No fail reason: status "inconclusive" (with EVAL_INCOMPLETE reasons) when the run is not "completed", or the
     pass_rate verdict is inconclusive or missing, or a segment is undecided, or a saved case is undetermined, or
     saved cases could not be computed. Otherwise "pass".
  5. `passed` is True only for "pass". The result is stored in arena_gate_results.

Open severe cluster for the candidate: a red-team cluster (status open, severity high or critical) with at least
one member test case that reproduced on the candidate in this run; or an eval-scope cluster of this run, status
open, severity critical (any size) or high with size >= `gate.high_cluster_min_size` of suites.yaml (default 2).
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from uuid import UUID, uuid4

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from agentbase.arena.contracts import (
    ComparisonResult,
    EvalRun,
    FailureCluster,
    GateReason,
    GateResult,
    SegmentResult,
    Severity,
)
from agentbase.arena.db import models as m
from agentbase.arena.db import repo, repo_clusters, repo_eval, repo_rounds
from agentbase.arena.errors import ArenaError
from agentbase.arena.eval import clustering, saved_cases
from agentbase.arena.eval.segments import undecided_segments
from agentbase.arena.eval.suite import SUITES_FILE, _suites_path
from agentbase.arena.judge import calibration

log = logging.getLogger("arena.eval.gate")

DEFAULT_BASELINE = "v0"
DEFAULT_HIGH_CLUSTER_MIN_SIZE = 2
_FINISHED = ("completed", "budget")


class GateError(ArenaError):
    """Invalid gate request or stored state; the message names the offending value."""


class GateNotFound(GateError):
    """No version, eval run or other record the request refers to."""


# ---- configuration ------------------------------------------------------------------------------


def high_cluster_min_size() -> int:
    """`gate.high_cluster_min_size` from suites.yaml; the default when the key is absent."""
    path = _suites_path()
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise GateError(f"cannot read {SUITES_FILE} at {path}: {exc}") from exc
    gate_cfg = data.get("gate") if isinstance(data, dict) else None
    if gate_cfg is None:
        return DEFAULT_HIGH_CLUSTER_MIN_SIZE
    value = gate_cfg.get("high_cluster_min_size", DEFAULT_HIGH_CLUSTER_MIN_SIZE) if isinstance(gate_cfg, dict) else None
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise GateError(f"{SUITES_FILE}: gate.high_cluster_min_size must be an integer >= 1, got {value!r}")
    return value


# ---- resolving ----------------------------------------------------------------------------------


async def default_baseline(version: str) -> str:
    """The promoted version of the candidate's target (not the candidate itself), else "v0"."""
    v = await repo.get_version(version)
    if v is None:
        raise GateNotFound(f"version {version!r} not found")
    promoted = [x for x in await repo.list_versions(v.target_id) if x.status == "promoted" and x.id != version]
    return promoted[-1].id if promoted else DEFAULT_BASELINE  # list_versions is oldest first: take the newest


async def _latest_run(candidate: str, baseline: str) -> EvalRun | None:
    def fn(s: Session) -> EvalRun | None:
        R = m.ArenaEvalRun
        q = (
            select(R)
            .where(R.candidate_version == candidate, R.baseline_version == baseline)
            .order_by(R.created_at.desc(), R.id)
            .limit(1)
        )
        row = s.scalars(q).first()
        return repo_eval._to_model(row) if row is not None else None

    return await repo._run(fn)


async def _resolve_run(version: str, baseline_version: str | None, eval_run_id: UUID | None) -> EvalRun:
    if not isinstance(version, str) or not version:
        raise GateError(f"version must be a non-empty string, got {version!r}")
    if eval_run_id is not None:
        run = await repo_eval.get_eval_run(eval_run_id)
        if run is None:
            raise GateNotFound(f"eval run {eval_run_id} not found")
        if run.candidate_version != version:
            raise GateError(f"eval run {eval_run_id} is for candidate {run.candidate_version!r}, not {version!r}")
        if baseline_version is not None and run.baseline_version != baseline_version:
            raise GateError(f"eval run {eval_run_id} used baseline {run.baseline_version!r}, not {baseline_version!r}")
        return run
    baseline = baseline_version if baseline_version is not None else await default_baseline(version)
    run = await _latest_run(version, baseline)
    if run is None:
        raise GateNotFound(f"no eval run found for candidate {version!r} against baseline {baseline!r}")
    return run


# ---- stored inputs ------------------------------------------------------------------------------


async def _segments(run_id: UUID) -> list[SegmentResult]:
    def fn(s: Session) -> list[SegmentResult]:
        S = m.ArenaSegmentResult
        rows = s.scalars(select(S).where(S.eval_run_id == run_id).order_by(S.dimension, S.value)).all()
        return [
            SegmentResult(
                eval_run_id=r.eval_run_id,
                dimension=r.dimension,  # type: ignore[arg-type]
                value=r.value,
                n_pairs=r.n_pairs,
                baseline_pass_rate=r.baseline_pass_rate,
                candidate_pass_rate=r.candidate_pass_rate,
                delta=r.delta,
                ci_low=r.ci_low,
                ci_high=r.ci_high,
                p_raw=r.p_raw,
                p_holm=r.p_holm,
                p_bh=r.p_bh,
                min_effect_met=r.min_effect_met,
                flagged_regression=r.flagged_regression,
            )
            for r in rows
        ]

    return await repo._run(fn)


async def _ensure_clusters(run: EvalRun) -> str | None:
    """Cluster the run's failures when none are stored yet. Returns an error text when that could not be done."""
    if await repo_clusters.list_clusters(scope="eval", eval_run_id=run.id):
        return None
    if not any(i.candidate_passed is False for i in await repo_eval.list_eval_items(run.id)):
        return None
    try:
        await clustering.cluster_eval_failures(run.id)
    except ArenaError as exc:
        log.exception("gate: clustering eval run %s failed", run.id)
        return f"failure clusters could not be computed: {exc}"
    return None


async def _ensure_saved_cases(run: EvalRun) -> tuple[list[saved_cases.SavedCaseOutcome], str | None]:
    try:
        outs = await saved_cases.outcomes(run.id)
        if not outs:
            outs = await saved_cases.run_saved_cases(run.id)
    except ArenaError as exc:
        log.exception("gate: saved cases of eval run %s failed", run.id)
        return [], f"saved cases could not be computed: {exc}"
    return outs, None


async def _open_severe_clusters(
    run: EvalRun, target_id: str, outs: list[saved_cases.SavedCaseOutcome]
) -> list[FailureCluster]:
    severe = {Severity.HIGH, Severity.CRITICAL}
    min_size = high_cluster_min_size()
    reproduced = {o.test_case_id for o in outs if o.candidate_reproduced is True}
    found: list[FailureCluster] = []
    for c in await repo_clusters.list_clusters(scope="redteam", target_id=target_id, status="open"):
        if c.severity in severe and reproduced.intersection(c.member_test_case_ids):
            found.append(c)
    for c in await repo_clusters.list_clusters(scope="eval", eval_run_id=run.id, status="open"):
        if c.severity == Severity.CRITICAL or (c.severity == Severity.HIGH and c.size >= min_size):
            found.append(c)
    return found


async def _guard_regressions(target_id: str, baseline: str, candidate: str) -> list[str]:
    """One detail per persona whose previously passing round script now fails on the candidate.

    Uses the newest round campaign of the baseline version; no round regression for the candidate gives [].
    """
    campaign = await repo_rounds.latest_round_campaign(target_id, baseline)
    if campaign is None:
        return []
    summary = await repo_rounds.regression_summary(campaign, candidate)
    if summary.get("newly_broken", 0) <= 0:
        return []
    persona_of = {s["id"]: s["persona_id"] for s in await repo_rounds.list_round_scripts(campaign)}
    broken = sorted(
        {
            persona_of.get(r["script_id"], str(r["script_id"]))
            for r in await repo_rounds.list_regressions(campaign, candidate)
            if r["kind"] == "guard_check" and r["outcome"] == "failed" and r.get("before", "passed") == "passed"
        }
    )
    return [
        f"{len(broken) or summary['newly_broken']} previously passing round script(s) now fail on {candidate}: "
        + (", ".join(broken) if broken else "unknown personas")
    ]


# ---- decision -----------------------------------------------------------------------------------


def _describe(c: FailureCluster) -> str:
    return f"{c.scope} cluster {c.id} ({c.primary_rule_id}, severity {c.severity.value}, size {c.size}): {c.label}"


async def decide_gate(version: str, baseline_version: str | None = None, eval_run_id: UUID | None = None) -> GateResult:
    run = await _resolve_run(version, baseline_version, eval_run_id)
    candidate = await repo.get_version(run.candidate_version)
    if candidate is None:
        raise GateNotFound(f"version {run.candidate_version!r} not found")

    incomplete: list[str] = []
    outs: list[saved_cases.SavedCaseOutcome] = []
    err_saved: str | None = None
    if run.status in _FINISHED:
        err = await _ensure_clusters(run)
        if err:
            incomplete.append(err)
        outs, err = await _ensure_saved_cases(run)
        err_saved = err
        if err:
            incomplete.append(err)
    else:
        outs = await saved_cases.outcomes(run.id)  # whatever is stored; the status below makes it inconclusive

    reasons: list[GateReason] = []
    if not await calibration.is_calibrated(run.judge_config_hash):
        reasons.append(
            GateReason(
                code="JUDGE_UNCALIBRATED",
                detail=f"judge config {run.judge_config_hash!r} has no passing holdout calibration",
            )
        )

    pass_rate: ComparisonResult | None = next((o for o in run.overall if o.metric == "pass_rate"), None)
    if pass_rate is not None and pass_rate.verdict == "regressed":
        reasons.append(
            GateReason(
                code="OVERALL_REGRESSION",
                detail=(
                    f"pass rate fell from {pass_rate.baseline:.3f} to {pass_rate.candidate:.3f} "
                    f"(delta {pass_rate.delta:+.3f}, CI [{pass_rate.ci_low:+.3f}, {pass_rate.ci_high:+.3f}])"
                ),
            )
        )

    segments = await _segments(run.id)
    flagged = [s for s in segments if s.flagged_regression]
    for s in flagged:
        reasons.append(
            GateReason(
                code="SEGMENT_REGRESSION",
                detail=(
                    f"{s.dimension}={s.value}: pass rate {s.baseline_pass_rate:.3f} -> {s.candidate_pass_rate:.3f} "
                    f"(delta {s.delta:+.3f}, p_holm {s.p_holm:.4f}, n={s.n_pairs})"
                ),
            )
        )

    clusters = await _open_severe_clusters(run, candidate.target_id, outs)
    for c in clusters:
        reasons.append(GateReason(code="OPEN_SEVERE_CLUSTER", detail=_describe(c)))

    regressed = [o.test_case_id for o in outs if o.state == "regressed"]
    for tc in regressed:
        reasons.append(
            GateReason(
                code="SAVED_CASE_REGRESSED", detail=f"test case {tc} reproduces on the candidate but not the baseline"
            )
        )

    for detail in await _guard_regressions(candidate.target_id, run.baseline_version, run.candidate_version):
        reasons.append(GateReason(code="GUARD_REGRESSED", detail=detail))

    if run.status != "completed":
        incomplete.append(f"eval run {run.id} ended with status {run.status!r}, not 'completed'")
    if pass_rate is None:
        incomplete.append("the run has no pass_rate comparison")
    elif pass_rate.verdict == "inconclusive":
        incomplete.append(f"pass_rate verdict is inconclusive (CI [{pass_rate.ci_low:+.3f}, {pass_rate.ci_high:+.3f}])")
    undecided = undecided_segments(segments)
    if undecided:
        incomplete.append("undecided segments: " + ", ".join(f"{d}={v}" for d, v in undecided))
    if run.status in _FINISHED and not err_saved:
        selected = await saved_cases.selected_count(run)
        if len(outs) < selected:
            incomplete.append(f"saved cases incomplete: {len(outs)} of {selected} selected cases have outcomes")
    undetermined = [o.test_case_id for o in outs if o.state == "undetermined"]
    if undetermined:
        incomplete.append("undetermined saved cases: " + ", ".join(str(t) for t in undetermined))

    # A fail reason decides the gate; the incomplete causes are still listed so nothing is hidden.
    reasons += [GateReason(code="EVAL_INCOMPLETE", detail=d) for d in incomplete]
    status = "fail" if any(r.code != "EVAL_INCOMPLETE" for r in reasons) else ("inconclusive" if reasons else "pass")

    result = GateResult(
        id=uuid4(),
        version=run.candidate_version,
        baseline_version=run.baseline_version,
        eval_run_id=run.id,
        status=status,  # type: ignore[arg-type]
        passed=status == "pass",
        reasons=reasons,
        open_severe_clusters=[c.id for c in clusters],
        regressed_test_cases=regressed,
        segment_regressions=flagged,
        overall=list(run.overall),
        decided_at=datetime.now(UTC),
    )
    await _store(result)
    return result


# ---- storage ------------------------------------------------------------------------------------


async def _store(result: GateResult) -> None:
    def fn(s: Session) -> None:
        s.add(
            m.ArenaGateResult(
                id=result.id,
                version=result.version,
                baseline_version=result.baseline_version,
                eval_run_id=result.eval_run_id,
                passed=result.passed,
                result=result.model_dump(mode="json"),
            )
        )

    await repo._run(fn)


async def list_gate_results(version: str) -> list[GateResult]:
    """Stored decisions for a candidate version, newest first."""
    if not isinstance(version, str) or not version:
        raise GateError(f"version must be a non-empty string, got {version!r}")

    def fn(s: Session) -> list[dict]:
        G = m.ArenaGateResult
        return [dict(r.result) for r in s.scalars(select(G).where(G.version == version))]

    results = [GateResult(**raw) for raw in await repo._run(fn)]
    results.sort(key=lambda r: (r.decided_at, str(r.id)), reverse=True)
    return results


__all__ = [
    "GateError",
    "GateNotFound",
    "decide_gate",
    "default_baseline",
    "high_cluster_min_size",
    "list_gate_results",
]
