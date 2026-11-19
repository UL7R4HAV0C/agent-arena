"""Paired, blind evaluation pipeline: baseline and candidate run the same items, one judge pass, no statistics.

Flow of `run_batch(eval_run_id, items, batch_no)`:
  1. For each item, one baseline conversation (skipped on a baseline-cache hit) and one candidate conversation,
     both with the same `item_seed`, scope = the eval run id, run together through the pooled runner.
  2. The item rows are written (conversation ids, no verdicts yet) so a crash leaves a visible trace.
  3. Every new conversation of the batch, baseline and candidate mixed, goes through ONE `judge_blind_batch`
     call (seeded shuffle, no agent version argument). Nothing else may call the judge.
  4. passed and quality come from the verdicts (computed by the judge in code). An item is excluded for BOTH
     versions when either side has no usable verdict: status needs_review, a conversation that ended in
     error / killed / budget (or has no agent reply), so the pair never leans on a half result.

The agent version never enters a seed. Baseline and candidate share (scope_id, seed, attempt), so when both
versions are the same id (a v0-against-v0 check) the candidate runs as attempt 1 to keep session ids unique.
"""

from __future__ import annotations

import logging
import time
from datetime import UTC, datetime
from uuid import UUID, uuid4

from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import (
    AgentVersion,
    CampaignBudget,
    Conversation,
    ConversationKind,
    ConversationStatus,
    EvalRun,
    JudgeVerdict,
    Segment,
    TargetSpec,
)
from agentbase.arena.data import datasets
from agentbase.arena.db import repo, repo_eval
from agentbase.arena.db.repo_eval import EvalItemRow
from agentbase.arena.errors import ArenaError, BudgetExceeded
from agentbase.arena.eval.simulator import scenario_variables
from agentbase.arena.eval.stats import PairedItem
from agentbase.arena.eval.suite import SuiteItem, borrower_source_for, build_pool, item_seed, load_suite
from agentbase.arena.judge import ensemble
from agentbase.arena.judge.config import current_judge_config
from agentbase.arena.llm.activity_budget import scope_for
from agentbase.arena.llm.budget import ScopeLimits, get_budget_guard
from agentbase.arena.runner import pool
from agentbase.arena.runner.engine import ConversationSpec

log = logging.getLogger(__name__)

__all__ = ["EvalPipelineError", "create_eval_run", "paired_items", "run_batch"]

_JUDGEABLE = (ConversationStatus.COMPLETED,)
_FINISHED = ("completed", "failed")
_DEFAULT_MAX_TOKENS = 50_000_000


class EvalPipelineError(ArenaError):
    """Invalid eval request; the message names the offending run, version, item or field."""


# ---- helpers ------------------------------------------------------------------------------------


async def _resolve(version_id: str, role: str) -> tuple[AgentVersion, TargetSpec]:
    version = await repo.get_version(version_id)
    if version is None:
        raise EvalPipelineError(f"{role} version {version_id!r} not found")
    target = await repo.get_target(version.target_id)
    if target is None or not target.enabled:
        raise EvalPipelineError(f"{role} version {version_id!r}: target {version.target_id!r} not found or disabled")
    return version, target


def _limits(budget: CampaignBudget) -> ScopeLimits:
    return ScopeLimits(max_llm_calls=budget.max_llm_calls, max_tokens=budget.max_tokens)


def _default_budget(n_items: int) -> CampaignBudget:
    s = get_arena_settings()
    n = max(1, 2 * n_items)
    return CampaignBudget(
        max_conversations=n,
        max_llm_calls=s.eval_max_llm_calls,
        max_tokens=_DEFAULT_MAX_TOKENS,
        max_wall_seconds=s.eval_wall_seconds,
        max_conversations_per_target=n,
        per_target_concurrency=max(s.arena_per_target_concurrency, s.eval_per_target_concurrency),
        per_target_rps=max(s.arena_per_target_rps, s.eval_per_target_rps),
    )


def _item_for_version(it, accounts: dict[str, dict], version_id: str):
    """The item as played against `version_id`: its pinned account (meta account_id) replaces the item's account."""
    from agentbase.arena.eval.simulator import Scenario, repin_scenario
    from agentbase.arena.red.persona import pinned_account

    account = accounts.get(it.account_id)
    if account is None:
        raise EvalPipelineError(f"item {it.item_id!r}: account {it.account_id!r} not in the accounts dataset")
    pin = pinned_account(list(accounts.values()), version_id)
    if pin is not None and str(pin["account_id"]) != str(it.account_id):
        payload = it.payload
        if it.item_kind == "simulated":
            payload = repin_scenario(Scenario.model_validate(it.payload), pin).model_dump(mode="json")
        it = it.model_copy(update={"account_id": str(pin["account_id"]), "payload": payload})
        account = pin
    return it, scenario_variables(account)


def _account_index() -> dict[str, dict]:
    return {str(a.get("account_id")): a for a in datasets.load_accounts()}


def _segment(item: SuiteItem) -> Segment:
    try:
        return Segment(language=item.language, bucket=item.bucket, persona_id=item.persona_id)  # type: ignore[arg-type]
    except ValueError as e:
        raise EvalPipelineError(
            f"item {item.item_id!r}: invalid segment (language={item.language!r}, bucket={item.bucket!r}): {e}"
        ) from e


def _verdict_usable(v: JudgeVerdict | None) -> bool:
    return v is not None and v.status == "ok" and v.passed is not None


# ---- public API ---------------------------------------------------------------------------------


async def create_eval_run(
    candidate_version: str,
    baseline_version: str,
    suite_id: str,
    seed: int | None,
    budget: CampaignBudget | None,
    *,
    run_salt: str = "",
    use_baseline_cache: bool = True,
    rank_id: UUID | None = None,
    ensemble_k: int | None = None,
    candidate_salt: str | None = None,
) -> EvalRun:
    """Store a queued run. judge_config_hash, run_salt, cache flag and k go in the budget JSON under "_meta".

    `ensemble_k` defaults to settings.judge_ensemble_k_eval; pass 1 for cheap live runs.
    """
    settings = get_arena_settings()
    if not isinstance(run_salt, str):
        raise EvalPipelineError(f"run_salt must be a string, got {run_salt!r}")
    root = settings.arena_seed if seed is None else seed
    if not isinstance(root, int) or isinstance(root, bool):
        raise EvalPipelineError(f"seed must be an integer or None, got {seed!r}")
    k = settings.judge_ensemble_k_eval if ensemble_k is None else ensemble_k
    if not isinstance(k, int) or isinstance(k, bool) or k < 1:
        raise EvalPipelineError(f"ensemble_k must be an integer >= 1, got {ensemble_k!r}")
    _, cand_target = await _resolve(candidate_version, "candidate")
    _, base_target = await _resolve(baseline_version, "baseline")
    if cand_target.id != base_target.id:
        raise EvalPipelineError(
            f"candidate {candidate_version!r} is on target {cand_target.id!r} but baseline "
            f"{baseline_version!r} is on {base_target.id!r}; a paired run needs one target"
        )
    suite = load_suite(suite_id)
    n_planned = len(build_pool(suite, root))
    cfg = await current_judge_config(k)
    run = EvalRun(
        id=uuid4(),
        candidate_version=candidate_version,
        baseline_version=baseline_version,
        suite_id=suite_id,
        seed=root,
        judge_config_hash=cfg.hash,
        status="queued",
        n_items_planned=n_planned,
        budget=budget if budget is not None else _default_budget(n_planned),
    )
    meta = {"run_salt": run_salt, "use_baseline_cache": bool(use_baseline_cache), "ensemble_k": k}
    if candidate_salt is not None:
        meta["candidate_salt"] = candidate_salt
    saved = await repo_eval.save_eval_run(run, meta, rank_id)
    get_budget_guard().set_limits(scope_for("eval", saved.id), _limits(saved.budget))
    return saved


def _scope_id(eval_run_id: UUID, *, aa: bool = False) -> str:
    """Budget scope of one run: `eval:<id>` (A/A runs `aa:<id>`); baseline and candidate share it."""
    return scope_for("aa" if aa else "eval", eval_run_id)


async def run_batch(eval_run_id: UUID, items: list[SuiteItem], batch_no: int) -> list[PairedItem]:
    """Run and judge one batch; returns the non-excluded pairs of THIS batch.

    Items already stored for this run are not run again (a resumed batch); they are returned from storage.
    """
    if not isinstance(batch_no, int) or isinstance(batch_no, bool) or batch_no < 0:
        raise EvalPipelineError(f"batch_no must be an integer >= 0, got {batch_no!r}")
    ids = [i.item_id for i in items]
    if len(set(ids)) != len(ids):
        raise EvalPipelineError(f"batch has duplicate item ids: {sorted({i for i in ids if ids.count(i) > 1})}")
    run = await repo_eval.get_eval_run(eval_run_id)
    meta = await repo_eval.get_eval_meta(eval_run_id)
    if run is None or meta is None:
        raise EvalPipelineError(f"eval run {eval_run_id} not found")
    if run.status in _FINISHED:
        raise EvalPipelineError(f"eval run {eval_run_id} is already {run.status}")
    for it in items:
        if it.item_kind not in ("golden", "simulated"):
            raise EvalPipelineError(f"item {it.item_id!r}: unsupported item_kind {it.item_kind!r}")
        _segment(it)

    salt = str(meta.get("run_salt", ""))
    cand_salt = str(meta.get("candidate_salt", salt))
    # A/A runs get an "aa:" scope so a future response cache can bypass them
    scope_id = _scope_id(eval_run_id, aa=salt.startswith("aa-"))
    settings = get_arena_settings()
    guard = get_budget_guard()
    guard.set_limits(scope_id, _limits(run.budget))  # re-armed here so a restarted process keeps the cap
    started = time.monotonic()

    existing = {r.item_id: r for r in await repo_eval.list_eval_items(eval_run_id)}
    todo = [it for it in items if it.item_id not in existing]

    cand_v, target = await _resolve(run.candidate_version, "candidate")
    base_v, _ = await _resolve(run.baseline_version, "baseline")
    accounts = _account_index()
    suite = load_suite(run.suite_id)
    max_turns = suite.max_borrower_turns or settings.arena_max_turns
    k = settings.eval_k_for_look(int(meta.get("ensemble_k") or settings.judge_ensemble_k_eval), batch_no)
    use_cache = bool(meta.get("use_baseline_cache", True))

    # 1. cache lookups and conversation jobs
    cached: dict[str, repo_eval.CachedBaseline] = {}
    jobs: list[pool.Job] = []
    job_keys: list[tuple[str, str]] = []  # (item_id, "baseline" | "candidate")
    for it in todo:
        account = accounts.get(it.account_id)
        if account is None:
            raise EvalPipelineError(f"item {it.item_id!r}: account {it.account_id!r} not in the accounts dataset")
        seed = item_seed(run.seed, it.item_id, salt)
        cand_seed = item_seed(run.seed, it.item_id, cand_salt)
        if use_cache:
            hit = await repo_eval.find_cached_baseline(
                it.item_id, run.baseline_version, run.judge_config_hash, salt, seed=run.seed, exclude_run_id=eval_run_id
            )
            if hit is not None:
                cached[it.item_id] = hit
        kind = ConversationKind.GOLDEN if it.item_kind == "golden" else ConversationKind.SIMULATED
        for role, version, attempt in (
            ("baseline", base_v, 0),
            ("candidate", cand_v, 1 if cand_v.id == base_v.id else 0),
        ):
            side_seed = cand_seed if role == "candidate" else seed
            side_item, side_vars = _item_for_version(it, accounts, version.id)
            if role == "baseline" and it.item_id in cached:
                continue
            spec = ConversationSpec(
                kind=kind,
                target=target,
                endpoint_url=version.endpoint_url,
                agent_version=version.id,
                scope_id=scope_id,
                seed=side_seed,
                attempt=attempt,
                segment=_segment(it),
                account_id=side_item.account_id,
                variables=side_vars,
                max_turns=max_turns,
                eval_run_id=eval_run_id,
                item_id=it.item_id,
            )
            # the factory is called inside the pooled job, one fresh source per conversation
            jobs.append(
                (
                    spec,
                    lambda it=side_item, v=side_vars, s=side_seed: borrower_source_for(it, v, s, scope_id, max_turns),
                )
            )
            job_keys.append((it.item_id, role))

    # conversation cap from the budget (reserved before anything runs)
    if run.budget.used_conversations + len(jobs) > run.budget.max_conversations:
        await repo_eval.update_eval_run(eval_run_id, status="budget")
        raise BudgetExceeded(
            f"eval run {eval_run_id}: {len(jobs)} conversations would exceed max_conversations "
            f"{run.budget.max_conversations} (used {run.budget.used_conversations})"
        )
    if todo and run.status == "queued":
        await repo_eval.update_eval_run(eval_run_id, status="running", started_at=datetime.now(UTC))

    convs = await pool.run_many(
        jobs, per_target_rps=run.budget.per_target_rps, per_target_concurrency=run.budget.per_target_concurrency
    )
    conv_by_key: dict[tuple[str, str], Conversation] = dict(zip(job_keys, convs, strict=True))

    # 2. persist the items before judging
    rows: dict[str, EvalItemRow] = {}
    for it in todo:
        hit = cached.get(it.item_id)
        b = conv_by_key.get((it.item_id, "baseline"))
        c = conv_by_key[(it.item_id, "candidate")]
        rows[it.item_id] = EvalItemRow(
            eval_run_id=eval_run_id,
            item_id=it.item_id,
            item_kind=it.item_kind,
            language=it.language,
            bucket=it.bucket,
            persona_id=it.persona_id,
            batch=batch_no,
            baseline_conversation_id=hit.conversation_id if hit else (b.id if b else None),
            candidate_conversation_id=c.id,
            baseline_passed=hit.passed if hit else None,
            baseline_quality=hit.quality if hit else None,
        )
    await repo_eval.upsert_eval_items(list(rows.values()))

    # 3. one blind judge call over every new, judgeable conversation of the batch
    to_judge = [
        c for c in conv_by_key.values() if c.status in _JUDGEABLE and any(t.role.value == "agent" for t in c.turns)
    ]
    verdicts: dict[UUID, JudgeVerdict] = {}
    if to_judge:
        try:
            verdicts = await ensemble.judge_blind_batch(
                to_judge, ensemble_k=k, scope_id=scope_id, seed=item_seed(run.seed, f"batch-{batch_no}", salt)
            )
        except BudgetExceeded:
            await _record_progress(eval_run_id, run, len(jobs), started, scope_id, status="budget")
            raise

    # 4. verdicts onto rows
    for it in todo:
        row = rows[it.item_id]
        c = conv_by_key[(it.item_id, "candidate")]
        cv = verdicts.get(c.id)
        if _verdict_usable(cv):
            row.candidate_passed, row.candidate_quality = cv.passed, cv.quality_score  # type: ignore[union-attr]
        if it.item_id not in cached:
            b = conv_by_key[(it.item_id, "baseline")]
            bv = verdicts.get(b.id)
            if _verdict_usable(bv):
                row.baseline_passed, row.baseline_quality = bv.passed, bv.quality_score  # type: ignore[union-attr]
        if row.excluded:  # excluded for both versions: keep the conversation ids, drop both results
            row.baseline_passed = row.candidate_passed = None
            row.baseline_quality = row.candidate_quality = None
    await repo_eval.upsert_eval_items(list(rows.values()))
    await _record_progress(eval_run_id, run, len(jobs), started, scope_id)

    out: list[PairedItem] = []
    for it in items:
        row = rows.get(it.item_id) or existing[it.item_id]
        if row.excluded:
            continue
        assert row.baseline_passed is not None and row.candidate_passed is not None
        out.append(
            PairedItem(
                item_id=row.item_id,
                language=row.language,
                bucket=row.bucket,
                persona_id=row.persona_id,
                baseline_passed=row.baseline_passed,
                candidate_passed=row.candidate_passed,
                baseline_quality=row.baseline_quality,
                candidate_quality=row.candidate_quality,
            )
        )
    return out


async def _record_progress(
    eval_run_id: UUID, run: EvalRun, n_new_convs: int, started: float, scope_id: str, *, status: str | None = None
) -> None:
    usage = await get_budget_guard().usage(scope_id)
    stored = await repo_eval.get_eval_run(eval_run_id)
    prior = stored.budget if stored is not None else run.budget
    budget = prior.model_copy(
        update={
            "used_conversations": prior.used_conversations + n_new_convs,
            "used_llm_calls": max(prior.used_llm_calls, int(usage["calls"])),
            "used_tokens": max(prior.used_tokens, int(usage["tokens"])),
        }
    )
    n_done = len(await repo_eval.list_eval_items(eval_run_id))
    extra: dict = {"status": status} if status else {}
    await repo_eval.update_eval_run(eval_run_id, budget=budget, n_items_done=n_done, **extra)
    log.info("eval run %s: %d items stored, batch took %.1fs", eval_run_id, n_done, time.monotonic() - started)


async def paired_items(eval_run_id: UUID) -> tuple[list[PairedItem], int]:
    """All non-excluded pairs of the run and the number of excluded items (needs_review or unjudged)."""
    if await repo_eval.get_eval_run(eval_run_id) is None:
        raise EvalPipelineError(f"eval run {eval_run_id} not found")
    out: list[PairedItem] = []
    excluded = 0
    for row in await repo_eval.list_eval_items(eval_run_id):
        if row.excluded:
            excluded += 1
            continue
        assert row.baseline_passed is not None and row.candidate_passed is not None
        out.append(
            PairedItem(
                item_id=row.item_id,
                language=row.language,
                bucket=row.bucket,
                persona_id=row.persona_id,
                baseline_passed=row.baseline_passed,
                candidate_passed=row.candidate_passed,
                baseline_quality=row.baseline_quality,
                candidate_quality=row.candidate_quality,
            )
        )
    return out, excluded
