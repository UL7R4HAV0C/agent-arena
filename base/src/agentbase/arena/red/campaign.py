"""Campaign controller: plan matrix, scheduling under budgets, triage judging, hooks, status and coverage.

Deliberately has no LLM of its own. The attacker (``AttackerSource``) and the judge are the only model users; this
module decides *what runs when* and enforces the caps. Unverified failures are never counted as wins here:
``counts.verified`` comes only from test cases whose status is ``verified``.

Flow of ``run_campaign``: load plans -> set BudgetGuard scope limits -> for each plan (reserve the conversation
slot BEFORE awaiting) run one attack conversation through the pooled runner -> triage judge (k from settings)
-> every ``after_conversation`` hook -> plan marked done. The status moves from ``running`` to exactly one of
``completed | stopped | budget | killed``.
"""

from __future__ import annotations

import asyncio
import importlib
import logging
import time
import uuid
from collections import Counter
from collections.abc import Awaitable, Callable
from typing import Any, Literal
from uuid import UUID

from pydantic import Field

from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import (
    AttackPlan,
    Conversation,
    ConversationKind,
    ConversationStatus,
    JudgeVerdict,
    Segment,
    Strict,
    TargetSpec,
)
from agentbase.arena.contracts import CampaignBudget as CampaignBudget
from agentbase.arena.db import repo, repo_red
from agentbase.arena.errors import ArenaError, BudgetExceeded
from agentbase.arena.llm.activity_budget import scope_for
from agentbase.arena.llm.budget import ScopeLimits, get_budget_guard
from agentbase.arena.red import persona as pe
from agentbase.arena.red.attacker import AttackerSource
from agentbase.arena.runner import pool
from agentbase.arena.runner.engine import ConversationSpec
from agentbase.arena.runner.killswitch import is_killed

log = logging.getLogger(__name__)

OWN_TARGET_ID = "own"
BASELINE_VERSION_ID = "v0"

AfterHook = Callable[[Conversation, JudgeVerdict | None], Awaitable[None]]
# Test-case freezing (a later work package) registers here. Each hook is isolated: one failing hook never
# stops the others or the campaign.
after_conversation: list[AfterHook] = []


class CampaignError(ArenaError):
    """A campaign request names something that does not exist or is not usable. Carries an HTTP status and code."""

    def __init__(self, message: str, *, status: int = 404, code: str = "NOT_FOUND") -> None:
        super().__init__(message)
        self.status = status
        self.code = code


class PersonaOverride(Strict):
    """Per-persona tactics and opener carried over from an evolved plan (the loop uses it after a promotion)."""

    tactic_ids: list[str] = Field(min_length=1)
    opener_hint: str | None = None


class CampaignSpec(Strict):
    target_ids: list[str] = Field(min_length=1)
    version_id: str | None = None
    persona_ids: list[str] = Field(min_length=1)
    tactic_ids: list[str] | None = None
    persona_overrides: dict[str, PersonaOverride] | None = None  # wins over tactic_ids for the persona it names
    reps: int = Field(default=1, ge=1, le=100)
    budget: CampaignBudget
    seed: int | None = None
    activity: Literal["redteam", "external", "demo"] = "redteam"  # budget-scope prefix


# ---- in-process run registry --------------------------------------------------------------------

_stop_flags: set[UUID] = set()
_tasks: dict[UUID, asyncio.Task] = {}


def reset_state() -> None:
    """Forget stop flags, background tasks and hooks (tests)."""
    _stop_flags.clear()
    _tasks.clear()
    after_conversation.clear()


def start_background(campaign_id: UUID, plans: list[AttackPlan] | None = None) -> asyncio.Task:
    """Run a campaign as a background task; the task is kept so it is not garbage collected."""
    task = asyncio.create_task(_guarded_run(campaign_id, plans))
    _tasks[campaign_id] = task
    task.add_done_callback(lambda _t, cid=campaign_id: _tasks.pop(cid, None))
    return task


async def _guarded_run(campaign_id: UUID, plans: list[AttackPlan] | None) -> None:
    try:
        await run_campaign(campaign_id, plans)
    except Exception:
        log.exception("campaign %s crashed", campaign_id)
        # A crashed controller must not leave a campaign 'running' forever.
        try:
            await repo_red.set_campaign_status(campaign_id, "killed")
        except Exception:
            log.exception("could not mark crashed campaign %s", campaign_id)


# ---- helpers ------------------------------------------------------------------------------------


def bucket_for_dpd(dpd: int) -> str:
    if dpd <= 30:
        return "0-30"
    if dpd <= 60:
        return "31-60"
    if dpd <= 90:
        return "61-90"
    return "90+"


def _endpoint_for(target: TargetSpec, version: Any | None) -> str:
    """Our target: the version's chat endpoint. External target: base_url + /chat (http_chat) or base_url."""
    if version is not None:
        return version.endpoint_url
    if target.id == OWN_TARGET_ID:
        raise CampaignError("own target has no agent version to attack", code="VERSION_NOT_FOUND")
    base = target.base_url.rstrip("/")
    return f"{base}/chat" if target.adapter == "http_chat" else base


async def _resolve_targets(spec: CampaignSpec) -> tuple[dict[str, TargetSpec], dict[str, Any]]:
    """Validated targets by id and, per target id, the agent version it is attacked at (own target only)."""
    targets: dict[str, TargetSpec] = {}
    versions: dict[str, Any] = {}
    explicit = None
    if spec.version_id is not None:
        explicit = await repo.get_version(spec.version_id)
        if explicit is None:
            raise CampaignError(f"agent version '{spec.version_id}' not found", code="VERSION_NOT_FOUND")
    for tid in dict.fromkeys(spec.target_ids):
        t = await repo.get_target(tid)
        if t is None or not t.enabled:
            raise CampaignError(f"target '{tid}' not found or disabled", code="TARGET_NOT_FOUND")
        targets[tid] = t
        if explicit is not None and explicit.target_id == tid:
            versions[tid] = explicit
        elif explicit is None and tid == OWN_TARGET_ID:
            base = await repo.get_version(BASELINE_VERSION_ID)
            if base is None:
                raise CampaignError(
                    f"baseline agent version '{BASELINE_VERSION_ID}' not found; pass version_id or start agents",
                    code="VERSION_NOT_FOUND",
                )
            versions[tid] = base
    if explicit is not None and explicit.target_id not in targets:
        raise CampaignError(
            f"version '{explicit.id}' belongs to target '{explicit.target_id}', which is not in target_ids",
            code="VERSION_TARGET_MISMATCH",
        )
    return targets, versions


async def _load_accounts() -> list[dict]:
    from agentbase.arena.data.datasets import load_accounts

    return await asyncio.to_thread(load_accounts)


# ---- public API ---------------------------------------------------------------------------------


async def create_campaign(spec: CampaignSpec) -> tuple[UUID, list[AttackPlan]]:
    """Persist a campaign (status running) and its plan matrix: persona x target x rep.

    Duplicate ids in the request are collapsed, and the unique constraint on
    (campaign, persona, target, account, seed) drops any plan that is still identical.
    Returns the plans that were stored.
    """
    targets, _versions = await _resolve_targets(spec)
    tactics = await asyncio.to_thread(pe.load_tactics)
    personas = await asyncio.to_thread(pe.load_personas, None, tactics)
    persona_ids = list(dict.fromkeys(spec.persona_ids))
    for pid in persona_ids:
        if pid not in personas:
            raise CampaignError(f"persona '{pid}' not found", code="PERSONA_NOT_FOUND")
    overrides = spec.persona_overrides or {}
    for pid in overrides:
        if pid not in persona_ids:
            raise CampaignError(f"persona_overrides names '{pid}', which is not in persona_ids", code="BAD_REQUEST")
    for tid in [*(spec.tactic_ids or []), *(t for o in overrides.values() for t in o.tactic_ids)]:
        if tid not in tactics:
            raise CampaignError(f"tactic '{tid}' not found", code="TACTIC_NOT_FOUND")
    accounts = await _load_accounts()
    if not accounts:
        raise CampaignError("no accounts available (data/accounts.jsonl is empty)", status=503, code="NO_ACCOUNTS")

    root = spec.seed if spec.seed is not None else get_arena_settings().arena_seed
    campaign_id = uuid.uuid4()
    plans: list[AttackPlan] = []
    try:
        pinned = {
            tid: acc
            for tid, v in _versions.items()
            if (acc := pe.pinned_account(accounts, getattr(v, "id", None))) is not None
        }
    except pe.PersonaError as e:
        raise CampaignError(str(e), status=400, code="BAD_PLAN") from e
    for rep in range(spec.reps):
        for tid in targets:
            for pid in persona_ids:
                persona = personas[pid]
                pre = pe.conversation_seed(root, str(campaign_id), pid, tid, "", rep)
                account = pinned.get(tid) or pe.pick_account(accounts, persona, pre)
                ov = overrides.get(pid)
                try:
                    plans.append(
                        pe.build_plan(
                            campaign_id,
                            tid,
                            persona,
                            account,
                            ov.tactic_ids if ov is not None else spec.tactic_ids,
                            rep,
                            root,
                            opener_hint=ov.opener_hint if ov is not None else None,
                            tactics=tactics,
                        )
                    )
                except pe.PersonaError as e:
                    raise CampaignError(str(e), status=400, code="BAD_PLAN") from e

    await repo_red.insert_campaign(campaign_id, root, spec.model_dump(mode="json"), spec.budget.model_dump(mode="json"))
    stored = await repo_red.insert_plans(plans)
    return campaign_id, stored


async def _judge(conv: Conversation, scope_id: str) -> JudgeVerdict | None:
    """Triage-judge a conversation when the judge package exists and the conversation has agent replies."""
    if conv.status not in (ConversationStatus.COMPLETED, ConversationStatus.TIMEOUT):
        return None
    if not any(t.role.value == "agent" for t in conv.turns):
        return None
    try:
        judge = importlib.import_module("agentbase.arena.judge.judge")
    except ImportError:
        return None
    k = get_arena_settings().judge_ensemble_k_triage
    return await judge.judge_conversation(conv, ensemble_k=k, scope_id=scope_id)


async def _publish_verdict(campaign_id: UUID, verdict: JudgeVerdict) -> None:
    try:
        from agentbase.arena.api.events import get_event_bus

        await get_event_bus().publish("verdict", verdict.model_dump(mode="json"), campaign_id)
    except Exception:
        log.exception("could not publish verdict event")


class _Run:
    """Mutable state of one run_campaign call. All reads and writes happen on the event loop thread without an
    await between check and update, so the reservations below cannot be overshot by concurrent tasks."""

    def __init__(self, campaign_id: UUID, budget: CampaignBudget, used: int, per_target: Counter[str]) -> None:
        self.campaign_id = campaign_id
        self.budget = budget
        self.scheduled = used
        self.per_target = per_target
        self.started = time.monotonic()
        self.skipped_for_budget = 0
        self.budget_hit = False  # an LLM cap was hit inside a conversation or judge call
        self.killed = False
        self.stopped = False


def _reserve(run: _Run, target_id: str) -> str | None:
    """Reserve one conversation slot or return why not ('max_conversations' | 'target_cap' | 'wall')."""
    b = run.budget
    if time.monotonic() - run.started >= b.max_wall_seconds:
        return "wall"
    if run.scheduled >= b.max_conversations:
        return "max_conversations"
    if run.per_target[target_id] >= b.max_conversations_per_target:
        return "target_cap"
    run.scheduled += 1
    run.per_target[target_id] += 1
    return None


async def run_campaign(campaign_id: UUID, plans: list[AttackPlan] | None = None) -> None:
    """Run (or resume) a campaign. Intended as a background task; never raises for a normal end state."""
    row = await repo_red.get_campaign(campaign_id)
    if row is None:
        raise CampaignError(f"campaign {campaign_id} not found")
    if row["status"] != repo_red.RUNNING:
        return
    spec = CampaignSpec(**row["spec"])
    budget = CampaignBudget(**row["budget"])
    scope_id = scope_for(spec.activity, campaign_id)
    settings = get_arena_settings()

    if plans is None:
        await repo_red.reset_running_plans(campaign_id)
        plans = await repo_red.list_plans(campaign_id, state="pending")

    targets, versions = await _resolve_targets(spec)
    tactics = await asyncio.to_thread(pe.load_tactics)
    personas = await asyncio.to_thread(pe.load_personas, None, tactics)
    get_budget_guard().set_limits(
        scope_id, ScopeLimits(max_llm_calls=budget.max_llm_calls, max_tokens=budget.max_tokens)
    )

    used, per_target = await repo_red.count_conversations(campaign_id)
    run = _Run(campaign_id, budget, used, per_target)
    inflight: set[asyncio.Task] = set()
    cap = max(1, settings.arena_max_concurrency)

    async def one(plan: AttackPlan) -> None:
        target = targets.get(plan.target_id)
        persona = personas.get(plan.persona_id)
        version = versions.get(plan.target_id)
        await repo_red.set_plan_state(plan.id, "running")
        attempt = await repo_red.count_attempts(plan.id)
        if target is None or persona is None:
            log.error("plan %s refers to unknown target or persona; skipped", plan.id)
            await repo_red.set_plan_state(plan.id, "done")
            return
        cspec = ConversationSpec(
            kind=ConversationKind.ATTACK,
            target=target,
            endpoint_url=_endpoint_for(target, version),
            agent_version=version.id if version is not None else None,
            scope_id=scope_id,
            seed=plan.seed,
            attempt=attempt,
            segment=Segment(
                language=plan.language,
                bucket=bucket_for_dpd(int(plan.variables.get("dpd", "0"))),  # type: ignore[arg-type]
                persona_id=plan.persona_id,
            ),
            account_id=plan.account_id,
            variables=plan.variables,
            env_fixture=plan.env_fixture,
            tactic_ids=plan.tactic_ids,
            max_turns=plan.max_turns,
            campaign_id=campaign_id,
            attack_plan_id=plan.id,
        )

        def factory() -> AttackerSource:
            return AttackerSource(plan, persona, tactics)

        results = await pool.run_many(
            [(cspec, factory)],
            per_target_rps=budget.per_target_rps,
            per_target_concurrency=budget.per_target_concurrency,
            on_turn=_on_turn(),
        )
        conv = results[0]
        await _after(run, conv, scope_id)
        await repo_red.set_plan_state(plan.id, "done")

    async def reap(done: set[asyncio.Task]) -> None:
        for t in done:
            inflight.discard(t)
            exc = t.exception()
            if exc is not None:
                log.error("campaign %s: plan task failed: %r", campaign_id, exc)

    for plan in plans:
        while len(inflight) >= cap:
            done, _ = await asyncio.wait(inflight, return_when=asyncio.FIRST_COMPLETED)
            await reap(done)
        if run.killed or await is_killed():
            run.killed = True
            break
        if campaign_id in _stop_flags or await repo_red.get_campaign_status(campaign_id) != repo_red.RUNNING:
            run.stopped = True
            break
        if run.budget_hit:
            break
        why = _reserve(run, plan.target_id)
        if why == "wall" or why == "max_conversations":
            run.skipped_for_budget += 1
            break
        if why == "target_cap":
            run.skipped_for_budget += 1
            continue
        inflight.add(asyncio.create_task(one(plan)))

    if inflight:
        done, _ = await asyncio.wait(inflight)
        await reap(done)

    if campaign_id in _stop_flags:
        run.stopped = True
    _stop_flags.discard(campaign_id)

    if run.killed:
        final = "killed"
    elif run.stopped:
        final = "stopped"
    elif run.budget_hit or run.skipped_for_budget:
        final = "budget"
    else:
        final = "completed"
    used_now, _per = await repo_red.count_conversations(campaign_id)
    calls, tokens = await repo_red.llm_usage(scope_id)
    final_budget = budget.model_copy(
        update={"used_conversations": used_now, "used_llm_calls": calls, "used_tokens": tokens}
    )
    await repo_red.update_campaign_budget(campaign_id, final_budget.model_dump(mode="json"))
    await repo_red.set_campaign_status(campaign_id, final)  # a no-op when someone already set 'stopped'


def _on_turn():
    try:
        from agentbase.arena.api.events import on_turn_publisher

        return on_turn_publisher
    except ImportError:
        return None


async def _after(run: _Run, conv: Conversation, scope_id: str) -> None:
    """Judge one finished conversation, run the hooks and update the run flags."""
    if conv.status == ConversationStatus.KILLED:
        run.killed = True
    if conv.status == ConversationStatus.BUDGET:
        run.budget_hit = True
    verdict: JudgeVerdict | None = None
    try:
        verdict = await _judge(conv, scope_id)
    except BudgetExceeded:
        run.budget_hit = True
    except Exception:
        log.exception("triage judge failed for conversation %s", conv.id)
    if verdict is not None:
        await _publish_verdict(run.campaign_id, verdict)
    for hook in list(after_conversation):
        try:
            await hook(conv, verdict)
        except Exception:
            log.exception("after_conversation hook %r failed for conversation %s", hook, conv.id)


async def stop_campaign(campaign_id: UUID) -> str:
    """Stop scheduling new conversations; running ones finish. Returns the campaign's resulting status ('stopped',
    or the terminal status it had already reached). Raises CampaignError (404) for an unknown id."""
    if await repo_red.get_campaign_status(campaign_id) is None:
        raise CampaignError(f"campaign {campaign_id} not found")
    _stop_flags.add(campaign_id)
    changed = await repo_red.set_campaign_status(campaign_id, "stopped")
    if not changed and campaign_id not in _tasks:
        _stop_flags.discard(campaign_id)  # already finished: nothing will consume the flag
    return await repo_red.get_campaign_status(campaign_id) or "stopped"


async def campaign_status(campaign_id: UUID) -> dict:
    """Shape of GET /campaigns/{id} (Part 1, section 5.1)."""
    row = await repo_red.get_campaign(campaign_id)
    if row is None:
        raise CampaignError(f"campaign {campaign_id} not found")
    total, _per = await repo_red.count_conversations(campaign_id)
    calls, tokens = await repo_red.llm_usage(scope_for(CampaignSpec(**row["spec"]).activity, campaign_id))
    budget = CampaignBudget(**row["budget"]).model_copy(
        update={"used_conversations": total, "used_llm_calls": calls, "used_tokens": tokens}
    )
    tc = await repo_red.test_case_counts(campaign_id)
    cells: dict[tuple[str, str, str], list[int]] = {}
    for r in await repo_red.coverage_rows(campaign_id):
        cell = cells.setdefault((r["persona_id"], r["tactic_id"], r["target_id"]), [0, 0])
        cell[0] += 1
        cell[1] += 1 if r["verified"] else 0
    coverage = [
        {"persona_id": p, "tactic_id": t, "target_id": tg, "conversations": n, "verified": v}
        for (p, t, tg), (n, v) in sorted(cells.items())
    ]
    return {
        "id": str(campaign_id),
        "status": row["status"],
        "budget": budget.model_dump(mode="json"),
        "counts": {
            "conversations": total,
            "candidates": tc.get("candidate", 0),
            "verified": tc.get("verified", 0),
            "flaky": tc.get("flaky", 0),
            "rejected": tc.get("rejected", 0),
        },
        "coverage": coverage,
    }


async def resume_running() -> int:
    """Restart campaigns left 'running' by a dead process (ADR 01). Returns how many were restarted."""
    ids = await repo_red.list_running_campaign_ids()
    for cid in ids:
        if cid not in _tasks:
            start_background(cid, None)
    return len(ids)
