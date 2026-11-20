"""RunController: the closed red-blue loop as an asyncio task per run, with a persisted event log.

Stage machine per round (a port of commands/loop.py with the human decision added, see docs/frontend/CONTRACT.md):

  baseline (round 1 only, own agents, unless skip_baseline)  -> golden-only eval of the start version; below
                                                                baseline_min_pass the run waits for a decision
  arena -> judge -> verify                                   -> campaign over the personas, triage judge, freeze
  clean round (no verified severe failure)                   -> round_end, next round; two clean rounds in a row
                                                                end the run (completed)
  patch -> DECISION (go / edit / reject) -> regress -> gate  -> a passing gate promotes the candidate (the human
                                                                "go" is the acceptance; auto_accept decides "go")
  release                                                    -> readiness of the final version, run_end

Every event is written to arena_run_events before readers are woken. Pause is honoured at the next stage boundary,
stop cancels the task (and stops the active campaign), the kill switch is checked at every boundary and while
waiting. One run at a time; runs left active by a dead process are marked `interrupted` at startup.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from sqlalchemy.exc import IntegrityError

from agentbase.arena.commands.loop import MAX_CLUSTERS, is_severe_verified, pick_clusters
from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import count_regressions
from agentbase.arena.db import repo_runs
from agentbase.arena.errors import ArenaError, BudgetExceeded, Killed
from agentbase.arena.runs import events
from agentbase.arena.runs.ops import EditInvalid, EvalOutcome, LiveOps, PatchRejected, PatchResult, RunOpError

log = logging.getLogger(__name__)

OWN_TARGET = "own"
POLL_S = 2.0  # campaign / eval progress polling (tests shorten it)
TICK_S = 1.0  # how often a waiting run re-checks the kill switch
VERIFY_TIMEOUT_S = 300.0
EVAL_TIMEOUT_S = 1700.0
LLM_CALLS_PER_CONV = 60
DEFAULT_WALL_S = 1700
COST_CHECK_S = 5.0  # inside the arena loop the cost ledger is read at most this often
EXTERNAL_MAX_CONVERSATIONS, EXTERNAL_CONCURRENCY, EXTERNAL_RPS = 30, 2, 1.0
EVOLVE_PLANS = 50
PROGRESS_HEARTBEAT_S = 10.0  # a progress event at least this often during baseline / gate
STAGES = ("agent", "baseline", "arena", "judge", "verify", "patch", "regress", "gate", "release")
MAX_DECISION_TIMEOUT_S = 6 * 3600  # decision_timeout_s is capped at this
USAGE_CACHE_TTL_S = 2.0  # an active run's LLM-usage aggregate is reused for this long (polled by every open tab)
USAGE_SETTLE_S = (
    30.0  # a run that ended longer ago than this no longer receives LLM calls: its usage is cached for good
)
MAX_ERROR_CHARS = 300
PATCH_ACTIONS = ("go", "edit", "reject")
BASELINE_ACTIONS = ("continue", "stop")
NEXT_CYCLE_ACTIONS = ("next_round", "stop")
DECISION_ACTIONS = {"patch": PATCH_ACTIONS, "baseline_low": BASELINE_ACTIONS, "next_cycle": NEXT_CYCLE_ACTIONS}
DECISION_STAGE = {"patch": "patch", "baseline_low": "baseline", "next_cycle": "gate"}


class RunApiError(Exception):
    """A request the manager refuses; the route renders it as {"error": {"code", "message"}}."""

    def __init__(self, status: int, code: str, message: str, extra: dict | None = None) -> None:
        super().__init__(message)
        self.status, self.code, self.message, self.extra = status, code, message, extra or {}


class RunEnded(Exception):
    """Internal: the run ends now with this status (killed / failed / stopped by a decision)."""

    def __init__(self, status: str, error: str | None = None) -> None:
        super().__init__(error or status)
        self.status, self.error = status, error


class CapReached(RunEnded):
    """The owner's cost or time cap was hit: the run stops cleanly (status `stopped`, summary.stop_reason)."""

    def __init__(self, reason: str, message: str, used: float, cap: float) -> None:
        super().__init__("stopped", None)
        self.reason, self.message, self.used, self.cap = reason, message, used, cap


async def row_cost_usd(row: dict[str, Any]) -> float | None:
    """USD a run has cost: the ledger rows attributed to it (same attribution as /runs/{id}/budget) times
    config/pricing.yaml. None when no price is configured."""
    from agentbase.arena.db import repo_insights
    from agentbase.arena.llm.activity_budget import load_pricing

    prices = load_pricing()
    if not any(pin > 0 or pout > 0 for pin, pout in prices.values()):
        return None
    rows = await repo_insights.llm_by_role(repo_runs.run_scope_filter(row))
    total = 0.0
    for r in rows:
        pin, pout = prices.get(r["model"], (0.0, 0.0))
        total += (r["tokens_in"] * pin + r["tokens_out"] * pout) / 1_000_000
    return total


async def run_cost_usd(run_id: UUID) -> float | None:
    row = await repo_runs.get_run(run_id)
    return None if row is None else await row_cost_usd(row)


@dataclass
class RunCtx:
    run_id: UUID
    config: dict[str, Any]
    task: asyncio.Task | None = None
    paused: bool = False
    stop_requested: bool = False
    resume_evt: asyncio.Event = field(default_factory=asyncio.Event)
    decision_evt: asyncio.Event = field(default_factory=asyncio.Event)
    active_campaign: str | None = None


# ---- read model -----------------------------------------------------------------------------------


def decision_view(d: dict[str, Any] | None) -> dict[str, Any] | None:
    if d is None:
        return None
    keys = (
        "id", "kind", "round", "attempt", "status", "patch_version", "parent_version", "recommendation", "change_log",
        "words_before", "words_after", "edited_version", "note", "created_at", "decided_at", "gate",
    )  # fmt: skip
    return {k: d.get(k) for k in keys}


_usage_cache: dict[
    str, tuple[float | None, dict[str, Any], bool]
] = {}  # run id -> (expires | None=forever, usage, terminal)


def _clean_error(text: str) -> str:
    """Exception text for run.error / error events: URLs and header-like secrets stripped, 300 characters at most."""
    text = re.sub(r"https?://\S+", "<url>", text)
    text = re.sub(r"(?i)\bbearer\s+\S+", "bearer <redacted>", text)
    text = re.sub(r"(?i)\b(authorization|api[-_ ]?key|token|secret|password)\b\s*[:=]\s*\S+", r"\1 <redacted>", text)
    return text if len(text) <= MAX_ERROR_CHARS else text[: MAX_ERROR_CHARS - 1] + "\u2026"


async def _run_usage(row: dict[str, Any]) -> dict[str, Any]:
    """The run's LLM-usage aggregate, cached: for good once the run settled (terminal for USAGE_SETTLE_S, so no call
    can still arrive), for USAGE_CACHE_TTL_S while it is active (every open tab polls it), not at all in the short
    window after it ended. One grouped query per computation (repo_runs.run_llm_usage), so GET /runs pays one
    aggregate for the single active run instead of one per listed run."""
    rid = row["id"]
    terminal = row["status"] in repo_runs.TERMINAL_STATUSES
    hit = _usage_cache.get(rid)
    now = time.monotonic()
    if hit is not None and hit[2] == terminal and (hit[0] is None or hit[0] > now):
        return hit[1]  # (an entry made while the run was active never serves the run once it ended)
    usage = await repo_runs.run_llm_usage(row)
    expires: float | None = now + USAGE_CACHE_TTL_S
    if terminal:
        from datetime import UTC, datetime

        ended = row.get("ended_at")
        settled = bool(ended) and (datetime.now(UTC) - datetime.fromisoformat(ended)).total_seconds() > USAGE_SETTLE_S
        expires = None if settled else now  # not settled: usable once, never served from the cache
    _usage_cache[rid] = (expires, usage, terminal)
    if len(_usage_cache) > 500:  # bounded: drop the oldest entries
        for k in list(_usage_cache)[:100]:
            _usage_cache.pop(k, None)
    return usage


def cost_configured() -> bool:
    """True when at least one model has a non-zero price in config/pricing.yaml (all 0.0 = prices not filled in)."""
    from agentbase.arena.llm.activity_budget import load_pricing

    try:
        return any(pin > 0 or pout > 0 for pin, pout in load_pricing().values())
    except Exception:  # noqa: BLE001 - a broken pricing file must not break the run object
        return False


async def build_run(row: dict[str, Any]) -> dict[str, Any]:
    """The `Run` object of the contract from a stored row (adds the pending decision and the call cap)."""
    cfg = row["config"]
    pending = await repo_runs.pending_decision(UUID(row["id"])) if row["status"] in repo_runs.ACTIVE_STATUSES else None
    usage = await _run_usage(row)
    by_activity = {a: usage["by_activity"].get(a, 0) for a in ("redteam", "eval", "patch", "regression", "triage")}
    by_activity.update({a: n for a, n in usage["by_activity"].items() if a not in by_activity})
    return {
        "id": row["id"], "status": row["status"], "config": cfg, "start_version": row["start_version"],
        "current_version": row["current_version"], "promoted_version": row["promoted_version"],
        "current_round": row["current_round"], "current_attempt": row["current_attempt"], "stage": row["stage"],
        "started_at": row["started_at"], "ended_at": row["ended_at"], "error": row["error"],
        "summary": row["summary"], "pending_decision": decision_view(pending), "rounds": row["rounds"],
        "campaign_ids": row["campaign_ids"], "calls_used": usage["calls"] or row["calls_used"],
        # the cap applies to the attack campaigns only: `arena_calls_used` is what it is compared with
        "arena_calls_used": row["calls_used"], "calls_cap": cfg.get("max_llm_calls"), "calls_cap_scope": "arena",
        "calls_by_activity": by_activity, "tokens_total": usage["tokens"], "cost_configured": cost_configured(),
        "target_id": row.get("target_id", OWN_TARGET), "note": row.get("note"), "starred": bool(row.get("starred")),
    }  # fmt: skip


def resolve_config(req: dict[str, Any], all_personas: list[str], default_suite: str) -> dict[str, Any]:
    """Fill the request defaults into the config stored with the run (limits come from the request model)."""
    personas = list(dict.fromkeys(req.get("personas") or all_personas))
    rounds = req["rounds"]
    return {
        "target_id": req.get("target_id") or OWN_TARGET,
        "personas": personas,
        "rounds": rounds,
        "attempts": req["attempts"],
        "parallel": req["parallel"],
        "max_llm_calls": req.get("max_llm_calls") or len(personas) * LLM_CALLS_PER_CONV * rounds,
        # max_minutes is the run-wide time cap (also the campaign wall clock); max_wall_seconds alone stays the
        # per-campaign safety net it always was
        "max_wall_seconds": req.get("max_wall_seconds")
        or (int(req["max_minutes"]) * 60 if req.get("max_minutes") else DEFAULT_WALL_S),
        "max_minutes": int(req["max_minutes"]) if req.get("max_minutes") else None,
        "max_cost_usd": float(req["max_cost_usd"]) if req.get("max_cost_usd") else None,
        "suite_id": req.get("suite_id") or default_suite,
        "k": req["k"],
        "auto_accept": bool(req["auto_accept"]),
        "baseline_min_pass": req["baseline_min_pass"],
        "skip_baseline": bool(req["skip_baseline"]),
        "decision_timeout_s": min(int(req.get("decision_timeout_s") or 0), MAX_DECISION_TIMEOUT_S),
    }  # fmt: skip


# ---- manager --------------------------------------------------------------------------------------


class RunManager:
    """Owns the in-process state of active runs; the routes talk only to this object."""

    def __init__(self) -> None:
        self.ops: Any = None  # tests assign a stub; None means LiveOps
        self._ctx: dict[UUID, RunCtx] = {}
        self._starting = False

    def get_ops(self) -> Any:
        if self.ops is None:
            self.ops = LiveOps()
        return self.ops

    def reset(self) -> None:
        """Forget in-process state (tests)."""
        for ctx in self._ctx.values():
            if ctx.task is not None and not ctx.task.done():
                ctx.task.cancel()
        self._ctx.clear()
        self._starting = False
        _usage_cache.clear()
        events.reset()

    def active_ctx(self, run_id: UUID) -> RunCtx | None:
        return self._ctx.get(run_id)

    async def start(self, config: dict[str, Any], start_version: str) -> UUID:
        if self._starting or any(c.task is not None and not c.task.done() for c in self._ctx.values()):
            raise RunApiError(409, "RUN_ACTIVE", "another run is active; stop it or wait for it to finish")
        self._starting = True  # no await between the check above and this line: two POSTs cannot both pass
        try:
            if await repo_runs.active_runs():
                raise RunApiError(409, "RUN_ACTIVE", "another run is active; stop it or wait for it to finish")
            run_id = uuid.uuid4()
            try:
                await repo_runs.create_run(
                    run_id, target_id=config["target_id"], config=config, start_version=start_version
                )
            except IntegrityError:  # uq_arena_runs_one_active: another process holds the single active slot
                raise RunApiError(
                    409, "RUN_ACTIVE", "another run is active; stop it or wait for it to finish"
                ) from None
            ctx = RunCtx(run_id=run_id, config=config)
            self._ctx[run_id] = ctx
            ctx.task = asyncio.create_task(self._guarded(ctx, start_version))
            return run_id
        finally:
            self._starting = False

    async def _guarded(self, ctx: RunCtx, start_version: str) -> None:
        try:
            await _Exec(self, ctx, start_version).execute()
        finally:
            self._ctx.pop(ctx.run_id, None)

    # ---- pause / resume / stop ----------------------------------------------------------------
    async def pause(self, run_id: UUID) -> dict[str, Any]:
        ctx = self._ctx.get(run_id)
        if ctx is None:
            raise RunApiError(409, "RUN_NOT_ACTIVE", "the run is not active")
        if not await repo_runs.set_status_if(run_id, "paused", ("running",)):
            raise RunApiError(409, "INVALID_STATE", "only a running run can be paused")
        ctx.paused = True
        ctx.resume_evt.clear()
        await events.emit(run_id, "paused", "run", {"effective": "next_stage_boundary"})
        return {"status": "paused"}

    async def resume(self, run_id: UUID) -> dict[str, Any]:
        ctx = self._ctx.get(run_id)
        if ctx is None:
            raise RunApiError(409, "RUN_NOT_ACTIVE", "the run is not active")
        if not await repo_runs.set_status_if(run_id, "running", ("paused",)):
            raise RunApiError(409, "INVALID_STATE", "only a paused run can be resumed")
        ctx.paused = False
        ctx.resume_evt.set()
        await events.emit(run_id, "resumed", "run", {})
        return {"status": "running"}

    async def stop(self, run_id: UUID) -> dict[str, Any]:
        ctx = self._ctx.get(run_id)
        row = await repo_runs.get_run(run_id)
        if row is None:
            raise RunApiError(404, "NOT_FOUND", f"run {run_id} not found")
        if row["status"] in repo_runs.TERMINAL_STATUSES:
            return {"status": row["status"]}
        if ctx is None or ctx.task is None or ctx.task.done():
            await _finish(run_id, "stopped", None, row["current_version"], None, row["current_round"])
            return {"status": "stopped"}
        ctx.stop_requested = True
        ctx.task.cancel()
        await asyncio.wait({ctx.task}, timeout=60)
        row = await repo_runs.get_run(run_id)
        if row is not None and row["status"] not in repo_runs.TERMINAL_STATUSES:
            # cancelled before the task ever ran: nothing cleaned up, so do it here
            if ctx.active_campaign:
                await self.get_ops().stop_campaign(ctx.active_campaign)
            await _finish(run_id, "stopped", None, row["current_version"], None, row["current_round"])
        return {"status": "stopped"}

    # ---- decisions ----------------------------------------------------------------------------
    async def decide(self, run_id: UUID, decision_id: UUID, body: dict[str, Any]) -> dict[str, Any]:
        d = await repo_runs.get_decision(decision_id)
        if d is None or d["run_id"] != str(run_id):
            raise RunApiError(404, "NOT_FOUND", f"decision {decision_id} not found for run {run_id}")
        if d["status"] != "pending":
            raise RunApiError(409, "DECISION_CLOSED", f"decision already closed with '{d['status']}'")
        action = body.get("action")
        allowed = DECISION_ACTIONS.get(d["kind"], ())
        if action not in allowed:
            raise RunApiError(422, "INVALID_ACTION", f"a {d['kind']} decision accepts {list(allowed)}, got {action!r}")
        edited: str | None = None
        if action != "edit" and body.get("system_prompt") is not None and d["kind"] == "next_cycle":
            raise RunApiError(422, "VALIDATION_ERROR", "a next_cycle decision takes no system_prompt")
        if action == "edit":
            prompt = body.get("system_prompt")
            if not isinstance(prompt, str) or not prompt.strip():
                raise RunApiError(422, "VALIDATION_ERROR", "edit requires a non-empty system_prompt")
            try:
                edited = await self.get_ops().create_edit_version(d["patch_version"], prompt)
            except EditInvalid as exc:
                raise RunApiError(422, "PROMPT_INVALID", str(exc), {"problems": exc.problems}) from exc
            except RunOpError as exc:
                raise RunApiError(
                    409 if exc.code == "VERSION_EXISTS" else 502, exc.code or "EDIT_FAILED", str(exc)
                ) from exc
        closed = await repo_runs.decide(
            decision_id, action, edited_version=edited, note=body.get("note"), decided_by="human"
        )
        if closed is None:
            if edited is not None:  # lost the race: nothing uses the edit version, do not leave it a live candidate
                with contextlib.suppress(Exception):
                    await self.get_ops().discard_edit_version(edited)
            raise RunApiError(409, "DECISION_CLOSED", "decision was closed by someone else")
        await events.emit(
            run_id, "decision_made", DECISION_STAGE.get(d["kind"], "patch"),
            {"decision_id": str(decision_id), "kind": d["kind"], "action": action, "decided_by": "human",
             "edited_version": edited, "note": body.get("note")},
            round_no=d["round"], attempt=d["attempt"] or None,
        )  # fmt: skip
        await repo_runs.set_status_if(run_id, "running", ("awaiting_decision",))
        ctx = self._ctx.get(run_id)
        if ctx is not None:
            ctx.decision_evt.set()
        row = await repo_runs.get_run(run_id)
        assert row is not None
        return {"decision": decision_view(closed), "run": await build_run(row)}


manager = RunManager()


async def _finish(
    run_id: UUID, status: str, error: str | None, version: str, ready: bool | None, round_no: int | None,
    summary: dict[str, Any] | None = None,
) -> None:  # fmt: skip
    """Write the terminal state and the run_end event (idempotent for a run already finished)."""
    row = await repo_runs.get_run(run_id)
    if row is not None and row["status"] in repo_runs.TERMINAL_STATUSES:
        return
    from datetime import UTC, datetime

    fields: dict[str, Any] = {"status": status, "ended_at": datetime.now(UTC), "stage": None}
    if error:
        fields["error"] = error
    if summary is not None:
        fields["summary"] = summary
    await repo_runs.update_run(run_id, **fields)
    await repo_runs.close_pending_decisions(run_id, f"run {status}")
    await events.emit(
        run_id, "run_end", "run", {"status": status, "version": version, "ready": ready}, round_no=round_no
    )


# ---- the state machine ----------------------------------------------------------------------------


class _Exec:
    def __init__(self, mgr: RunManager, ctx: RunCtx, start_version: str) -> None:
        self.mgr, self.ctx, self.cfg = mgr, ctx, ctx.config
        self.run_id = ctx.run_id
        self.ops = mgr.get_ops()
        self.start_version = start_version
        self.current = start_version
        self.promoted: str | None = None
        self.rnd = 0
        self.attempt: int | None = None
        self.last_attempt = 0
        self.rounds: list[dict[str, Any]] = []
        self.campaign_ids: dict[str, str] = {}
        self.calls_by_round: dict[int, int] = {}
        self.eval_run_ids: list[str] = []
        self.own = self.cfg["target_id"] == OWN_TARGET
        self.clean_streak = 0
        self.ready: bool | None = None
        self.last_gate: str | None = None  # gate status of the last round's last gated attempt
        self.unresolved = False  # the last round ended with a non-passing gate and nothing promoted
        self._last_progress: dict[str, dict] = {}
        self._last_progress_ts: dict[str, float] = {}
        self._t0 = time.monotonic()
        self._idle_s = 0.0  # time spent paused or waiting for a human: it does not count toward max_minutes
        self._last_cost_check = float("-inf")
        self.stop_reason: str | None = None

    # ---- plumbing ------------------------------------------------------------------------------
    async def _emit(self, kind: str, stage: str, payload: dict | None = None, attempt: int | None = None) -> None:
        await events.emit(
            self.run_id, kind, stage, payload, round_no=self.rnd or None,
            attempt=attempt if attempt is not None else self.attempt,
        )  # fmt: skip

    async def _progress(self, stage: str, payload: dict) -> None:
        """Emit a progress event when it differs from the last one of this stage, or as a heartbeat once
        PROGRESS_HEARTBEAT_S passed (so a long silent phase still shows life); never 2 s duplicates."""
        key = f"{stage}:{self.rnd}:{self.attempt}"
        now = time.monotonic()
        if (
            self._last_progress.get(key) != payload
            or now - self._last_progress_ts.get(key, now) >= PROGRESS_HEARTBEAT_S
        ):
            self._last_progress[key] = payload
            self._last_progress_ts[key] = now
            await self._emit("progress", stage, payload)
        else:
            self._last_progress_ts.setdefault(key, now)

    async def _save(self, **extra: Any) -> None:
        await repo_runs.update_run(
            self.run_id, rounds=self.rounds, campaign_ids=self.campaign_ids,
            calls_used=sum(self.calls_by_round.values()), summary={"eval_run_ids": list(self.eval_run_ids)}, **extra,
        )  # fmt: skip

    async def _note_eval(self, p: dict) -> None:
        """Remember the eval run behind a progress report so its LLM calls count toward the run."""
        eid = p.get("eval_run_id")
        if eid and eid not in self.eval_run_ids:
            self.eval_run_ids.append(eid)
            await self._save()

    async def _stage(self, stage: str) -> None:
        await self._save(stage=stage, current_round=self.rnd, current_attempt=self.attempt or 0)

    async def _start(self, stage: str, payload: dict | None = None) -> None:
        await self._stage(stage)
        await self._emit("stage_start", stage, payload or {})

    async def _check_kill(self) -> None:
        if await self.ops.is_killed():
            raise RunEnded("killed", "the global kill switch was set")

    async def _wait(self, evt: asyncio.Event, timeout: float) -> None:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(evt.wait(), timeout)

    def _elapsed_s(self) -> float:
        return time.monotonic() - self._t0 - self._idle_s

    async def _check_caps(self, *, throttle: bool = False) -> None:
        """The owner's run-wide caps (config max_minutes / max_cost_usd): raise CapReached when one is hit. The cost
        ledger query is throttled (COST_CHECK_S) inside the arena loop and always run at a stage boundary."""
        cap_min = self.cfg.get("max_minutes")
        if cap_min and self._elapsed_s() >= cap_min * 60:
            raise CapReached(
                "time_cap_reached", f"stopped: the {cap_min}-minute time cap was reached",
                round(self._elapsed_s() / 60, 1), cap_min,
            )  # fmt: skip
        cap_usd = self.cfg.get("max_cost_usd")
        if cap_usd:
            now = time.monotonic()
            if throttle and now - self._last_cost_check < COST_CHECK_S:
                return
            self._last_cost_check = now
            used = await run_cost_usd(self.run_id)
            if used is not None and used >= cap_usd:
                raise CapReached(
                    "cost_cap_reached", f"stopped: the ${cap_usd:g} cost cap was reached (${used:.4f} used)",
                    round(used, 6), cap_usd,
                )  # fmt: skip

    async def _boundary(self) -> None:
        """Between stages: honour the kill switch, a requested pause and the cost / time caps."""
        await self._check_kill()
        if self.ctx.paused:
            await self._emit("info", "run", {"message": "paused at a stage boundary"})
            paused_since = time.monotonic()
            try:
                while self.ctx.paused:
                    await self._wait(self.ctx.resume_evt, TICK_S)
                    await self._check_kill()
            finally:
                self._idle_s += time.monotonic() - paused_since
        await self._check_caps()

    # ---- entry ---------------------------------------------------------------------------------
    async def execute(self) -> None:
        status, error = "completed", None
        try:
            await self._main()
        except asyncio.CancelledError:
            if not self.ctx.stop_requested:
                raise  # process shutdown: the row stays active and is marked interrupted at the next startup
            status = "stopped"
        except CapReached as exc:
            status, error = "stopped", None
            self.stop_reason = exc.reason
            with contextlib.suppress(Exception):
                await self._emit(
                    "info", "run",
                    {"message": exc.message, "reason": exc.reason, "used": exc.used, "cap": exc.cap},
                )  # fmt: skip
        except RunEnded as exc:
            status, error = exc.status, exc.error
        except BudgetExceeded as exc:
            status, error = "failed", _clean_error(f"budget exceeded: {exc}")
            await self._error("BUDGET_EXCEEDED", error)
        except Killed as exc:
            status, error = "killed", str(exc)
        except Exception as exc:  # noqa: BLE001 - a run never crashes the process; it fails with the reason
            log.exception("run %s failed", self.run_id)
            status, error = "failed", _clean_error(f"{type(exc).__name__}: {exc}")
            await self._error(getattr(exc, "code", "") or "RUN_FAILED", error)
        if error and status == "failed" and not self._error_sent:
            await self._error("RUN_FAILED", error)
        if status in ("stopped", "killed", "failed") and self.ctx.active_campaign:
            await self.ops.stop_campaign(self.ctx.active_campaign)
        if self.last_attempt:  # a finished run keeps the last attempt it made (the stage bookkeeping resets it to 0)
            with contextlib.suppress(Exception):
                await repo_runs.update_run(self.run_id, current_attempt=self.last_attempt)
        await _finish(self.run_id, status, error, self.current, self.ready, self.rnd or None, self._summary())
        events.forget(self.run_id)

    _error_sent = False

    async def _error(self, code: str, message: str) -> None:
        self._error_sent = True
        with contextlib.suppress(Exception):
            await self._emit("error", "run", {"code": code, "message": message})

    def _summary(self) -> dict[str, Any]:
        return {
            "rounds": len(self.rounds), "clean_streak": self.clean_streak, "version": self.current,
            "promoted_version": self.promoted, "ready": self.ready, "last_gate": self.last_gate,
            "unresolved": self.unresolved, "stop_reason": self.stop_reason,
            "calls_used": sum(self.calls_by_round.values()), "eval_run_ids": list(self.eval_run_ids),
        }  # fmt: skip

    # ---- main loop -----------------------------------------------------------------------------
    async def _main(self) -> None:
        cfg = self.cfg
        await repo_runs.set_status_if(self.run_id, "running", ("queued",))
        await self._emit(
            "run_started", "run",
            {"config": cfg, "start_version": self.start_version, "target_id": cfg["target_id"]},
        )  # fmt: skip
        await self._emit("stage_end", "agent", {"version": self.start_version, "target_id": cfg["target_id"]})
        need_clean = get_arena_settings().readiness_clean_rounds
        carry: dict[str, dict] | None = None
        for rnd in range(1, cfg["rounds"] + 1):
            self.rnd, self.attempt = rnd, None
            await self._boundary()
            rs: dict[str, Any] = {
                "round": rnd, "version": self.current, "campaign_id": None, "conversations": 0,
                "verified_failures": 0, "severe_failures": 0, "clean": None, "failure_rate": 0.0,
                "clean_streak": self.clean_streak, "attempts": [],
            }  # fmt: skip
            self.rounds.append(rs)
            await self._save(current_round=rnd, current_attempt=0, current_version=self.current)
            if rnd == 1 and self.own and not cfg["skip_baseline"]:
                await self._baseline()
            attacked = self.current
            campaign_id, st = await self._arena(rs, attacked, carry)
            conversations = st["counts"]["conversations"]
            rs["conversations"] = conversations
            clean, table, picked = await self._judge_verify(rs, campaign_id, st)
            gate_status: str | None = None
            promoted_to: str | None = None
            if not clean and self.own and picked:
                promoted_to, gate_status = await self._patch_attempts(rs, campaign_id, picked)
            elif not clean and self.own:
                await self._emit("info", "patch", {"message": "no open severe cluster, nothing to patch"})
            self.clean_streak = self.clean_streak + 1 if clean else 0
            self.last_gate = gate_status
            self.unresolved = gate_status in ("fail", "inconclusive") and not promoted_to
            rate = rs["failure_rate"]
            await self.ops.append_armsrace(
                {
                    "generation": rnd - 1, "campaign_generation": 0, "campaign_id": campaign_id, "version": attacked,
                    "conversations": conversations, "verified_failures": rs["verified_failures"],
                    "attack_success_rate": rate, "gate_status": gate_status,
                }
            )  # fmt: skip
            if promoted_to:
                self.current = self.promoted = promoted_to
                self.clean_streak = 0
            rs["clean_streak"] = self.clean_streak
            await self._save(current_version=self.current, promoted_version=self.promoted)
            await self._emit(
                "round_end", "run",
                {"round": rnd, "clean": clean, "clean_streak": self.clean_streak, "version": attacked,
                 "failure_rate": rate, "promoted": bool(promoted_to), "promoted_version": promoted_to},
            )  # fmt: skip
            if self.clean_streak >= need_clean:
                await self._emit("info", "run", {"message": f"stop: {self.clean_streak} consecutive clean rounds"})
                break
            if rnd == cfg["rounds"]:
                if self.unresolved:
                    await self._emit(
                        "info", "gate",
                        {"message": f"last round ended with gate {gate_status}; nothing promoted"},
                    )  # fmt: skip
                break
            if self.unresolved:
                await self._ask_next_cycle(rs, gate_status, rnd)
            carry = await self._evolve(campaign_id)
        await self._release()

    async def _ask_next_cycle(self, rs: dict[str, Any], gate_status: str | None, rnd: int) -> None:
        """The round's gate did not pass and rounds remain: ask the human before another cycle starts."""
        att = next((a for a in reversed(rs["attempts"]) if a.get("gate")), None) or {}
        gate = att.get("gate") or {}
        reasons = [
            {"code": str(r.get("code", "")), "detail": str(r.get("detail", ""))} for r in gate.get("reasons") or []
        ]
        verdict = (gate_status or "fail").upper()
        reason = "; ".join(f"{r['code']}: {r['detail']}" if r["detail"] else r["code"] for r in reasons[:3])
        reason = reason or f"the gate verdict is {verdict}"
        left = self.cfg["rounds"] - rnd
        rec = (
            f"Round {rnd} ended with gate {verdict} ({reason}); nothing was promoted. "
            f"Run the next cycle ({left} round{'s' if left != 1 else ''} left) or stop here."
        )
        view = {
            "verdict": verdict, "status": gate_status, "reason": reason, "failed_checks": reasons,
            "eval_run_id": gate.get("eval_run_id"), "gate_result_id": gate.get("gate_result_id"),
            "candidate": att.get("candidate_version"), "round": rnd, "attempt": att.get("attempt"),
            "rounds_left": left,
        }  # fmt: skip
        self.attempt = att.get("attempt")
        d = await repo_runs.create_decision(
            self.run_id, kind="next_cycle", round=rnd, attempt=att.get("attempt") or 0,
            patch_version=att.get("candidate_version"), parent_version=self.current, recommendation=rec, gate=view,
        )  # fmt: skip
        closed = await self._decision("gate", d, auto_action="next_round")
        self.attempt = None
        if closed["status"] == "stop":
            await self._emit("info", "gate", {"message": f"stopped by decision after round {rnd}"})
            raise RunEnded("stopped", None)

    # ---- baseline ------------------------------------------------------------------------------
    async def _baseline(self) -> None:
        cfg, v = self.cfg, self.current
        await self._boundary()
        await self._start("baseline", {"suite_id": "baseline", "version": v, "k": cfg["k"]})

        async def progress(p: dict) -> None:
            await self._note_eval(p)
            payload = {"done": p["done"], "total": p["total"], "passed": p["passed"]}
            if p.get("items_judged") is not None:  # what `passed` is counted over (the final n_judged can be < total)
                payload["judged"] = p["items_judged"]
            await self._progress("baseline", payload)

        out: EvalOutcome = await self._eval(v, v, "baseline", cluster=False, progress=progress, stage="baseline")
        await self._note_eval({"eval_run_id": out.eval_run_id})
        if out.pass_rate is None:
            raise RunEnded(
                "failed", f"the baseline eval {out.eval_run_id} ended '{out.status}' with no judged golden item"
            )
        below = out.pass_rate < cfg["baseline_min_pass"]
        await self._emit(
            "stage_end", "baseline",
            {"pass_rate": round(out.pass_rate, 4), "eval_run_id": out.eval_run_id, "below_threshold": below,
             "n_judged": out.n_judged, "n_passed": out.n_passed},
        )  # fmt: skip
        if not below:
            return
        rec = (
            f"Golden pass rate of {v} is {out.pass_rate:.0%}, below the {cfg['baseline_min_pass']:.0%} threshold. "
            "Continue to attack it anyway, or stop the run."
        )
        d = await repo_runs.create_decision(
            self.run_id, kind="baseline_low", round=1, attempt=0, parent_version=v, recommendation=rec
        )
        decided = await self._decision("baseline", d, auto_action="continue")
        if decided["status"] == "stop":
            raise RunEnded("stopped", None)

    async def _gate_with_progress(self, candidate: str, baseline: str, eval_run_id: str) -> dict[str, Any]:
        """ops.gate (saved-case replays + decision) with a progress heartbeat so the stage never goes silent."""
        task = asyncio.ensure_future(self.ops.gate(candidate, baseline, eval_run_id))
        probe = getattr(self.ops, "saved_case_progress", None)
        try:
            while not task.done():
                await asyncio.wait({task}, timeout=min(POLL_S, PROGRESS_HEARTBEAT_S))
                if task.done():
                    break
                p = {"done": 0, "total": 0}
                if probe is not None:
                    with contextlib.suppress(Exception):
                        p = await probe(UUID(eval_run_id))
                await self._progress("gate", {"done": p["done"], "total": p["total"], "phase": "saved_cases"})
        except BaseException:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            raise
        return await task

    async def _eval(
        self, candidate: str, baseline: str, suite: str, *, cluster: bool, progress: Any, stage: str
    ) -> EvalOutcome:
        try:
            return await asyncio.wait_for(
                self.ops.run_eval(candidate, baseline, suite, self.cfg["k"], cluster=cluster, on_progress=progress),
                EVAL_TIMEOUT_S,
            )
        except TimeoutError:
            raise RunEnded("failed", f"the {stage} eval did not finish within {EVAL_TIMEOUT_S:g}s") from None

    # ---- decisions -----------------------------------------------------------------------------
    async def _decision(self, stage: str, d: dict[str, Any], *, auto_action: str) -> dict[str, Any]:
        """Announce a decision and wait for it (or decide it at once under auto_accept). Returns the closed row.

        With config `decision_timeout_s` > 0 an unanswered decision is closed after that long by the safe default:
        `continue` for a low baseline, `reject` for a patch, `stop` for a next cycle (decided_by "timeout").
        0 waits for ever."""
        did = UUID(d["id"])
        view = decision_view(d)
        timeout_s = float(self.cfg.get("decision_timeout_s") or 0)
        timeout_s = min(timeout_s, MAX_DECISION_TIMEOUT_S) if timeout_s > 0 else 0.0
        await self._emit(
            "decision_needed", stage, {"decision": view, "timeout_s": timeout_s or None}, attempt=d["attempt"] or None
        )
        if self.cfg["auto_accept"]:
            closed = await repo_runs.decide(did, auto_action, decided_by="auto_accept")
            await self._emit(
                "decision_made", stage,
                {"decision_id": d["id"], "kind": d["kind"], "action": auto_action, "decided_by": "auto_accept",
                 "edited_version": None, "note": None},
                attempt=d["attempt"] or None,
            )  # fmt: skip
            return closed or d
        await repo_runs.set_status_if(self.run_id, "awaiting_decision", ("running", "paused"))
        self.ctx.paused = False
        waiting_since = time.monotonic()
        try:
            return await self._wait_decision(did, d, stage, timeout_s, waiting_since)
        finally:
            self._idle_s += time.monotonic() - waiting_since

    async def _wait_decision(
        self, did: UUID, d: dict[str, Any], stage: str, timeout_s: float, waiting_since: float
    ) -> dict[str, Any]:
        safe_action = {"baseline_low": "continue", "next_cycle": "stop"}.get(d["kind"], "reject")
        while True:
            self.ctx.decision_evt.clear()
            cur = await repo_runs.get_decision(did)
            if cur is not None and cur["status"] != "pending":
                await repo_runs.set_status_if(self.run_id, "running", ("awaiting_decision",))
                return cur
            await self._check_kill()
            if timeout_s and time.monotonic() - waiting_since >= timeout_s:
                note = f"no decision within {timeout_s:g}s; took the safe default ({safe_action})"
                closed = await repo_runs.decide(did, safe_action, note=note, decided_by="timeout")
                if closed is not None:  # None: a human answered at this very moment; the next pass returns that
                    await self._emit(
                        "decision_made", stage,
                        {"decision_id": d["id"], "kind": d["kind"], "action": safe_action, "decided_by": "timeout",
                         "edited_version": None, "note": note},
                        attempt=d["attempt"] or None,
                    )  # fmt: skip
                continue
            await self._wait(self.ctx.decision_evt, TICK_S)

    # ---- arena / judge / verify ----------------------------------------------------------------
    def _spec(self, version: str, carry: dict[str, dict] | None, remaining_calls: int) -> dict[str, Any]:
        cfg = self.cfg
        personas = list(cfg["personas"])
        n = len(personas)
        budget: dict[str, Any] = {
            "max_conversations": n, "max_llm_calls": remaining_calls, "max_tokens": n * 40000,
            "max_wall_seconds": int(cfg["max_wall_seconds"]), "max_conversations_per_target": n,
            "per_target_concurrency": cfg["parallel"],
        }  # fmt: skip
        spec: dict[str, Any] = {
            "target_ids": [cfg["target_id"]], "version_id": version, "persona_ids": personas, "reps": 1,
            "budget": budget,
        }  # fmt: skip
        if not self.own:
            budget["max_conversations"] = budget["max_conversations_per_target"] = min(n, EXTERNAL_MAX_CONVERSATIONS)
            budget["per_target_concurrency"] = min(cfg["parallel"], EXTERNAL_CONCURRENCY)
            budget["per_target_rps"] = EXTERNAL_RPS
            spec["activity"] = "external"
        overrides = {p: v for p, v in (carry or {}).items() if p in personas}
        if overrides:
            spec["persona_overrides"] = overrides
        return spec

    async def _arena(self, rs: dict[str, Any], version: str, carry: dict[str, dict] | None) -> tuple[str, dict]:
        cfg = self.cfg
        await self._boundary()
        remaining = cfg["max_llm_calls"] - sum(c for r, c in self.calls_by_round.items() if r != self.rnd)
        if remaining <= 0:
            msg = f"the run's LLM-call cap ({cfg['max_llm_calls']}) is used up before round {self.rnd}"
            await self._error("BUDGET_EXCEEDED", msg)
            raise RunEnded("failed", msg)
        await self._stage("arena")
        try:
            campaign_id, planned = await self.ops.start_campaign(self._spec(version, carry, remaining))
        except RunOpError as exc:
            if carry and exc.code == "TACTIC_NOT_FOUND":
                campaign_id, planned = await self.ops.start_campaign(self._spec(version, None, remaining))
            else:
                raise
        self.ctx.active_campaign = campaign_id
        self.campaign_ids[str(self.rnd)] = campaign_id
        rs["campaign_id"] = campaign_id
        await self._save()
        await self._emit(
            "stage_start", "arena", {"campaign_id": campaign_id, "personas": cfg["personas"], "planned": planned}
        )
        deadline = time.monotonic() + cfg["max_wall_seconds"] + 120
        last: dict | None = None
        while True:
            st = await self.ops.campaign_status(campaign_id)
            rows = await self.ops.campaign_progress(campaign_id)
            by: dict[str, dict] = {
                p: {"status": "queued", "conversation_id": None, "turns": 0} for p in cfg["personas"]
            }
            for r in rows:
                by[r["persona_id"]] = {
                    "status": r["status"],
                    "conversation_id": r["conversation_id"],
                    "turns": r["turns"],
                }
            done = sum(1 for r in rows if r["status"] != "running")
            payload = {"done": done, "planned": planned, "by_persona": by}
            used = int(st.get("budget", {}).get("used_llm_calls", 0))
            if used != self.calls_by_round.get(self.rnd):
                self.calls_by_round[self.rnd] = used
                await self._save()
            if payload != last:
                last = payload
                await self._emit("progress", "arena", payload)
            if st["status"] != "running":
                break
            if await self.ops.is_killed():
                raise RunEnded("killed", "the global kill switch was set")
            await self._check_caps(throttle=True)
            if time.monotonic() > deadline:
                raise RunEnded("failed", f"campaign {campaign_id} still running after the wall-clock limit")
            await asyncio.sleep(POLL_S)
        self.ctx.active_campaign = None
        if st["status"] == "killed":
            raise RunEnded("killed", f"campaign {campaign_id} was killed (kill switch or crash)")
        n = st["counts"]["conversations"]
        if st["status"] == "stopped":
            raise RunEnded("failed", f"campaign {campaign_id} was stopped from outside the run")
        if n == 0:
            msg = (
                f"campaign {campaign_id} ended '{st['status']}' before any conversation ran (LLM-call cap {remaining})"
            )
            await self._error("BUDGET_EXCEEDED" if st["status"] == "budget" else "RUN_FAILED", msg)
            raise RunEnded("failed", msg)
        if st["status"] == "budget":
            await self._emit(
                "info", "arena", {"message": f"campaign hit its budget; the round uses {n} conversation(s)"}
            )
        await self._emit("stage_end", "arena", {"campaign_id": campaign_id, "conversations": n, "status": st["status"]})
        return campaign_id, st

    async def _judge_verify(
        self, rs: dict[str, Any], campaign_id: str, st: dict
    ) -> tuple[bool, list[dict], list[dict]]:
        # judge: the campaign triage-judges each conversation as it ends, so this stage reports what is done
        await self._boundary()
        rows = await self.ops.campaign_progress(campaign_id)
        total, judged = len(rows), sum(1 for r in rows if r["judged"])
        await self._start("judge", {"total": total})
        await self._emit("progress", "judge", {"judged": judged, "total": total})
        await self._emit("stage_end", "judge", {"judged": judged, "total": total})
        # verify: wait for verification of candidates, freeze the round, read the table
        await self._boundary()
        await self._start("verify", {"campaign_id": campaign_id})
        deadline = time.monotonic() + VERIFY_TIMEOUT_S
        while st["counts"].get("candidates", 0) > 0 and time.monotonic() + POLL_S <= deadline:
            await asyncio.sleep(POLL_S)
            await self._check_kill()
            st = await self.ops.campaign_status(campaign_id)
        if st["counts"].get("candidates", 0) > 0:
            await self._emit("info", "verify", {"message": f"{st['counts']['candidates']} case(s) still unverified"})
        await self.ops.freeze_round(campaign_id)
        table = await self.ops.round_table(campaign_id)
        severe = [r for r in table if is_severe_verified(r)]
        clean = not severe and not any(r.get("outcome") == "review" for r in table)
        verified = int(st["counts"].get("verified", 0))
        conversations = int(st["counts"]["conversations"])
        rs.update(
            conversations=conversations, verified_failures=verified, severe_failures=len(severe), clean=clean,
            failure_rate=round(verified / conversations, 4) if conversations > 0 else 0.0,
        )  # fmt: skip
        picked: list[dict] = []
        labels: list[str] = []
        if not clean and self.own:
            clusters = await self.ops.open_clusters(self.cfg["target_id"], MAX_CLUSTERS * 2)
            labels = [f"{c['primary_rule_id']}/{c['severity']}/size {c['size']}" for c in clusters]
            picked = pick_clusters(clusters)
        await self._save()
        await self._emit(
            "stage_end", "verify",
            {"failed": sum(1 for r in table if r.get("outcome") == "failed"), "verified": verified,
             "severe": len(severe), "clean": clean, "clusters": labels},
        )  # fmt: skip
        return clean, table, picked

    # ---- patch / decision / regress / gate -----------------------------------------------------
    async def _patch_attempts(
        self, rs: dict[str, Any], campaign_id: str, picked: list[dict]
    ) -> tuple[str | None, str | None]:
        cfg = self.cfg
        last_gate: str | None = None
        for attempt in range(1, cfg["attempts"] + 1):
            self.attempt = self.last_attempt = attempt
            att: dict[str, Any] = {
                "attempt": attempt, "patch_version": None, "decision": None,
                "regression": None, "gate": None, "promoted": False,
            }  # fmt: skip
            rs["attempts"].append(att)
            await self._save(current_attempt=attempt)
            parent = self.current
            await self._boundary()
            await self._start("patch", {"parent": parent, "clusters": [str(c["id"]) for c in picked]})
            try:
                pr: PatchResult = await self.ops.propose_patch(parent, [str(c["id"]) for c in picked])
            except PatchRejected as exc:
                att["decision"] = "patch_rejected"
                await self._save()
                await self._emit(
                    "stage_end", "patch", {"rejected": True, "problems": exc.problems[:5], "parent": parent}
                )
                continue
            att["patch_version"] = pr.version
            await self._save()
            await self._emit(
                "stage_end", "patch",
                {"version": pr.version, "parent": parent, "change_log": pr.change_log,
                 "words_before": pr.words_before, "words_after": pr.words_after},
            )  # fmt: skip
            await self._boundary()
            d = await repo_runs.create_decision(
                self.run_id, kind="patch", round=self.rnd, attempt=attempt, patch_version=pr.version,
                parent_version=parent, recommendation=_recommendation(pr), change_log=pr.change_log,
                words_before=pr.words_before, words_after=pr.words_after,
            )  # fmt: skip
            closed = await self._decision("patch", d, auto_action="go")
            action = closed["status"]
            att["decision"] = action
            att["decided_by"] = closed.get("decided_by")  # human | auto_accept | timeout | system
            await self._save()
            if action not in ("go", "edit"):  # reject (or a run-level close): discard the patch, next attempt
                continue
            candidate = closed.get("edited_version") or pr.version if action == "edit" else pr.version
            att["candidate_version"] = candidate
            # regress
            await self._boundary()
            await self._start("regress", {"candidate": candidate, "campaign_id": campaign_id})
            reg = await self.ops.regression(campaign_id, candidate)
            counts = _reg_counts(reg)
            att["regression"] = counts
            await self._save()
            await self._emit("stage_end", "regress", {**counts, "rows": reg.get("table", [])})
            # gate
            await self._boundary()
            suite = cfg["suite_id"]
            await self._start("gate", {"candidate": candidate, "baseline": parent, "suite_id": suite})

            async def progress(p: dict) -> None:
                await self._note_eval(p)
                await self._progress("gate", {"done": p["done"], "total": p["total"], "phase": "eval"})

            try:
                out = await self._eval(candidate, parent, suite, cluster=True, progress=progress, stage="gate")
                await self._note_eval({"eval_run_id": out.eval_run_id})
                gate = await self._gate_with_progress(candidate, parent, out.eval_run_id)
                eval_run_id = out.eval_run_id
            except RunEnded as exc:
                if exc.status != "failed":
                    raise
                gate, eval_run_id = (
                    {
                        "id": None,
                        "status": "inconclusive",
                        "reasons": [{"code": "EVAL_INCOMPLETE", "detail": exc.error or ""}],
                    },
                    None,
                )
            gate_view = {
                "status": gate["status"],
                "reasons": gate["reasons"],
                "eval_run_id": eval_run_id,
                "gate_result_id": gate["id"],
            }
            att["gate"] = gate_view
            last_gate = gate["status"]
            await self._save()
            await self._emit("stage_end", "gate", gate_view)
            if gate["status"] == "pass":
                await self.ops.promote(candidate, gate["id"])
                att["promoted"] = True
                await self._save()
                await self._emit(
                    "info", "gate",
                    {"message": f"{candidate} promoted", "version": candidate, "accepted_by": closed.get("decided_by")},
                )  # fmt: skip
                return candidate, last_gate
        self.attempt = None
        return None, last_gate

    async def _evolve(self, campaign_id: str) -> dict[str, dict] | None:
        try:
            carry = await self.ops.evolve(campaign_id, min(len(self.cfg["personas"]), EVOLVE_PLANS)) or None
        except (ArenaError, RunOpError) as exc:
            await self._emit("info", "arena", {"message": f"could not evolve the attackers: {exc}"})
            return None
        return carry

    async def _release(self) -> None:
        self.rnd = self.rnd or 1
        self.attempt = None
        if not self.own:
            return
        await self._boundary()
        await self._start("release", {"version": self.current})
        verdict = await self.ops.readiness(self.current)
        self.ready = bool(verdict["ready"])
        await self._emit(
            "stage_end", "release", {"ready": self.ready, "checks": verdict["checks"], "version": self.current}
        )


def _recommendation(pr: PatchResult) -> str:
    rules = sorted({e.get("rule_id", "") for e in pr.change_log if e.get("rule_id")})
    head = f"Patch {pr.version} changes the prompt to address " + (
        ", ".join(rules) if rules else "the failing clusters"
    )
    if pr.words_before is not None and pr.words_after is not None:
        head += f" ({pr.words_before} -> {pr.words_after} words)"
    return head + ". Go runs persona regression and the gate; a passing gate promotes it."


def _reg_counts(reg: dict | None) -> dict[str, int]:
    """Counts of a regression table; same buckets as the gate and the CLI (contracts.count_regressions)."""
    return count_regressions((reg or {}).get("table", []))
