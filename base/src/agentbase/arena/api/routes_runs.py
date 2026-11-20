"""Run routes: start and watch the orchestrated red-blue loop (see arena/runs/controller.py and
docs/frontend/CONTRACT.md).

POST /runs answers 201 at once; the run is an asyncio task in this process (single uvicorn worker). Progress is the
append-only event log in `arena_run_events`: GET /runs/{id}/events?after= polls it, GET /runs/{id}/stream is the same
log as server-sent events (replay from Last-Event-ID, then live). Runs left active by a dead process are marked
`interrupted` at startup.
"""

from __future__ import annotations

import json
import logging
import math
import statistics
import time
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from agentbase.arena.api.deps import ArenaRoute, api_error
from agentbase.arena.db import repo, repo_analytics, repo_runs
from agentbase.arena.errors import ArenaError
from agentbase.arena.eval.suite import default_suite_id, load_suite
from agentbase.arena.red.persona import default_persona_ids, load_personas
from agentbase.arena.runs import events
from agentbase.arena.runs.controller import (
    MAX_DECISION_TIMEOUT_S,
    OWN_TARGET,
    RunApiError,
    _run_usage,
    build_run,
    cost_configured,
    manager,
    resolve_config,
)

log = logging.getLogger(__name__)

router = APIRouter(route_class=ArenaRoute)

KEEPALIVE_S = 15.0
STREAM_TICK_S = 1.0
EVENTS_PAGE = 200


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    start_version: str = Field(min_length=1, max_length=100)
    target_id: str = Field(default=OWN_TARGET, min_length=1, max_length=100)
    personas: list[str] | None = Field(default=None, min_length=1)
    rounds: int = Field(default=3, ge=1, le=10)
    attempts: int = Field(default=2, ge=1, le=5)
    parallel: int = Field(default=10, ge=1, le=10)
    max_llm_calls: int | None = Field(default=None, ge=1)
    max_wall_seconds: int | None = Field(default=None, ge=30)
    # run-wide caps the owner picks before the run: stop cleanly (status stopped, summary.stop_reason
    # cost_cap_reached / time_cap_reached) once the ledger cost / the active minutes reach them
    max_cost_usd: float | None = Field(default=None, gt=0)
    max_minutes: int | None = Field(default=None, ge=1, le=1440)
    suite_id: str | None = None
    k: int = Field(default=1, ge=1, le=3)
    auto_accept: bool = False
    baseline_min_pass: float = Field(default=0.0, ge=0, le=1)  # 0 = baseline is informational; >0 asks a human below it
    skip_baseline: bool = False
    # 0 = a pending decision waits for ever; > 0 closes it after that many seconds with the safe default
    # (baseline_low -> continue, patch -> reject, decided_by "timeout"). At most 6 hours.
    decision_timeout_s: int = Field(default=0, ge=0, le=MAX_DECISION_TIMEOUT_S)


class DecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: str
    system_prompt: str | None = None
    note: str | None = Field(default=None, max_length=2000)


def _api(e: RunApiError) -> JSONResponse:
    body: dict[str, Any] = {"code": e.code, "message": e.message, **e.extra}
    return JSONResponse({"error": body}, status_code=e.status)


async def _run_or_404(run_id: UUID) -> dict[str, Any]:
    row = await repo_runs.get_run(run_id)
    if row is None:
        raise api_error(404, "NOT_FOUND", f"run {run_id} not found")
    return row


@router.post("/runs", status_code=201)
async def post_run(body: RunRequest):
    if await manager.get_ops().is_killed():
        raise api_error(503, "KILLED", "the kill switch is set; resume before starting a run")
    version = await repo.get_version(body.start_version)
    if version is None:
        raise api_error(404, "VERSION_NOT_FOUND", f"agent version {body.start_version!r} not found")
    if version.target_id != body.target_id:
        raise api_error(
            422, "VERSION_TARGET_MISMATCH",
            f"version {body.start_version!r} belongs to target {version.target_id!r}, not {body.target_id!r}",
        )  # fmt: skip
    target = await repo.get_target(body.target_id)
    if target is None or not target.enabled:
        raise api_error(404, "TARGET_NOT_FOUND", f"target {body.target_id!r} not found or disabled")
    personas_all = load_personas()
    known = list(personas_all)
    unknown = [p for p in (body.personas or []) if p not in known]
    if unknown:
        raise api_error(422, "PERSONA_NOT_FOUND", f"unknown persona(s): {unknown}")
    suite = body.suite_id or default_suite_id()
    try:
        load_suite(suite)
    except ArenaError as exc:
        raise api_error(422, "SUITE_NOT_FOUND", str(exc)) from exc
    config = resolve_config(body.model_dump(), default_persona_ids(personas_all), default_suite_id())
    try:
        run_id = await manager.start(config, body.start_version)
    except RunApiError as exc:
        return _api(exc)
    return JSONResponse({"run_id": str(run_id)}, status_code=201)


@router.get("/runs")
async def list_runs(limit: int = 50) -> dict:
    rows = await repo_runs.list_runs(max(1, min(limit, 200)))
    return {"items": [await build_run(r) for r in rows]}


class RunPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str | None = Field(default=None, max_length=2000)
    starred: bool | None = None


def _persona_view(scripts: list[dict[str, Any]]) -> dict[str, dict[str, str | None]]:
    """persona -> {outcome, severity} from the run's round scripts: failed beats review beats passed."""
    order = {"passed": 0, "review": 1, "failed": 2}
    out: dict[str, dict[str, str | None]] = {}
    for sc in scripts:
        cur = out.setdefault(sc["persona_id"], {"outcome": sc["outcome"], "severity": None})
        if order[sc["outcome"]] > order[cur["outcome"] or "passed"]:
            cur["outcome"] = sc["outcome"]
        if sc["outcome"] == "failed":
            cur["severity"] = repo_analytics.worst(cur["severity"], sc["severity"])
    return out


def _delta(a: str | None, b: str | None) -> str:
    if a is None or b is None:
        return "n/a"
    if a == b:
        return "same"
    if a == "failed" and b == "passed":
        return "fixed"
    if a == "passed" and b == "failed":
        return "regressed"
    return "n/a"  # a side needed review: neither a fix nor a regression


ESTIMATE_HISTORY = 20


def _p90(vals: list[float]) -> float:
    """Nearest-rank 90th percentile (the max below 10 samples)."""
    v = sorted(vals)
    return v[max(0, math.ceil(0.9 * len(v)) - 1)]


def _ceil_to(x: float, step: float) -> float:
    return math.ceil(x / step - 1e-9) * step


def _waves(n: int, parallel: int) -> int:
    return max(1, math.ceil(n / max(1, parallel)))


STAGE_ORDER = ("baseline", "arena", "judge", "verify", "patch", "regression", "gate")
_STAGE_NAME = {"regress": "regression"}
# how each stage grows with the selected personas: fixed, per wave of parallel conversations, or sublinear (the
# judge / verify / regression work follows the failures, which grow slower than the persona count: sqrt)
_FIXED, _WAVES, _SQRT = "fixed", "waves", "sqrt"
STAGE_SCALING = {"baseline": _FIXED, "arena": _WAVES, "judge": _SQRT, "verify": _SQRT, "patch": _FIXED,
                 "regression": _SQRT, "gate": _FIXED}  # fmt: skip
PER_ROUND = set(STAGE_ORDER) - {"baseline"}


async def _stage_seconds(run_id: UUID) -> list[tuple[str, float]]:
    """(stage, active seconds) per stage occurrence, from stage_start/stage_end events, with the time spent
    waiting for a human decision (decision_needed -> decision_made) taken out of the stage it fell into."""
    asked: dict[str, datetime] = {}
    waits: list[tuple[datetime, datetime]] = []
    starts: dict[tuple, datetime] = {}
    spans: list[tuple[str, datetime, datetime]] = []
    for e in await repo_runs.list_events(run_id, 0, 5000):
        p, t = e["payload"], datetime.fromisoformat(e["ts"])
        if e["kind"] == "decision_needed" and (p.get("decision") or {}).get("id"):
            asked[p["decision"]["id"]] = t
        elif e["kind"] == "decision_made" and p.get("decision_id") in asked:
            waits.append((asked.pop(p["decision_id"]), t))
        elif e["kind"] == "stage_start":
            starts[(e["round"], e["attempt"], e["stage"])] = t
        elif e["kind"] == "stage_end":
            t0 = starts.pop((e["round"], e["attempt"], e["stage"]), None)
            if t0 is not None:
                spans.append((e["stage"], t0, t))
    out = []
    for stage, t0, t1 in spans:
        name = _STAGE_NAME.get(stage, stage)
        if name not in STAGE_SCALING:
            continue
        held = sum(max(0.0, (min(t1, b) - max(t0, a)).total_seconds()) for a, b in waits)
        out.append((name, max((t1 - t0).total_seconds() - held, 0.0)))
    return out


def _stage_unit(stage: str, sec: float, n: int, parallel: int) -> float:
    kind = STAGE_SCALING[stage]
    return sec / _waves(n, parallel) if kind == _WAVES else sec / math.sqrt(n) if kind == _SQRT else sec


def _stage_scale(stage: str, n: int, parallel: int) -> float:
    kind = STAGE_SCALING[stage]
    return float(_waves(n, parallel)) if kind == _WAVES else math.sqrt(n) if kind == _SQRT else 1.0


def build_estimate(
    runs: list[dict[str, Any]], n_personas: int, rounds: int, attempts: int, parallel: int, priced: bool
) -> dict[str, Any]:
    """Pure part of GET /runs/estimate. `runs` = one dict per completed run: `n` personas, `parallel`, `stages`
    [(stage, active seconds)], `pp_usd` (attack cost per persona per round) / `round_usd` (every other cost per
    round) / `calls_unit` (calls per persona per round), each None when unknown.

    Time = baseline once + rounds x (arena waves x per-wave time + judge/verify/regression ~ sqrt(personas) + patch
    + gate); patch and gate repeat per attempt (1 for low/typical, `attempts` for high). low/typical/high are the
    min/median/P90 of the per-stage samples, summed. Cost = rounds x (personas x per-persona + fixed per round)."""
    samples: dict[str, list[float]] = {st: [] for st in STAGE_ORDER}
    for r in runs:
        for st, sec in r["stages"]:
            samples[st].append(_stage_unit(st, sec, r["n"], r["parallel"]))
    stat = {"low": min, "typical": statistics.median, "high": _p90}
    breakdown: dict[str, Any] = {}
    totals = {k: 0.0 for k in stat}
    for st in STAGE_ORDER:
        vals = samples[st]
        row: dict[str, float] | None = None
        if vals:
            row = {}
            for k, fn in stat.items():
                reps = attempts if (k == "high" and st in ("patch", "gate")) else 1
                mult = 1 if st == "baseline" else rounds * (reps if st in ("patch", "gate") else 1)
                row[k] = round(fn(vals) * _stage_scale(st, n_personas, parallel) * mult / 60, 1)
                totals[k] += row[k]
        breakdown[st] = row
    minutes = {k: round(v, 1) for k, v in totals.items()} if runs and any(samples.values()) else None
    cost = None
    pp = [r["pp_usd"] for r in runs if r.get("pp_usd") is not None]
    ov = [r["round_usd"] for r in runs if r.get("round_usd") is not None]
    if priced and pp and ov:
        cost = {k: round(rounds * (n_personas * fn(pp) + fn(ov)), 4) for k, fn in stat.items()}
    cu = [r["calls_unit"] for r in runs if r.get("calls_unit")]
    calls = round(statistics.median(cu) * n_personas * rounds) if cu else None
    sug_cost = _ceil_to(cost["high"] * 1.5, 0.5) if cost else None
    sug_min = _ceil_to(minutes["high"] * 1.5, 5) if minutes else None
    return {
        "estimated_cost_usd": cost, "estimated_minutes": minutes, "estimated_calls": calls,
        "minutes_by_stage": breakdown if minutes else None,
        "cost_parts_usd": {
            "per_persona_per_round": round(statistics.median(pp), 4) if cost else None,
            "fixed_per_round": round(statistics.median(ov), 4) if cost else None,
        },
        "basis": (
            f"median / P90 of {len(runs)} completed runs here; time = baseline once + rounds x (arena waves of "
            f"{parallel} parallel conversations + judge/verify/regression ~ sqrt(personas) + patch + gate)"
            if runs else "no completed runs here yet"
        ),
        "n_runs": len(runs), "cost_configured": priced, "personas": n_personas, "rounds": rounds,
        "parallel": parallel, "waves": _waves(n_personas, parallel),
        "suggested_max_cost_usd": max(0.5, sug_cost) if sug_cost is not None else None,
        "suggested_max_minutes": int(max(5, sug_min)) if sug_min is not None else None,
    }  # fmt: skip


@router.get("/runs/estimate")
async def run_estimate(
    personas: str | None = None, rounds: int = Query(1, ge=1, le=10), attempts: int = Query(1, ge=1, le=5),
    k: int = Query(1, ge=1, le=3), suite: str | None = None, parallel: int = Query(10, ge=1, le=10),
) -> dict:  # fmt: skip
    """What a run of this size would take and cost, modelled per stage from the completed runs here (see
    build_estimate). k and suite are accepted but not used. The personas default to the tested set."""
    from agentbase.arena.llm.activity_budget import load_pricing

    allp = load_personas()
    ids = list(dict.fromkeys(x.strip() for x in (personas or "").split(",") if x.strip())) or default_persona_ids(allp)
    unknown = [p for p in ids if p not in allp]
    if unknown:
        raise api_error(422, "PERSONA_NOT_FOUND", f"unknown persona(s): {unknown}")
    priced = cost_configured()
    prices = load_pricing() if priced else {}
    runs: list[dict[str, Any]] = []
    for r in await repo_runs.list_runs(ESTIMATE_HISTORY * 3):
        if len(runs) >= ESTIMATE_HISTORY:
            break
        cfg = r.get("config") or {}
        n_rounds, n = len(r.get("rounds") or []), len(cfg.get("personas") or [])
        if r["status"] != "completed" or not (n_rounds and n):
            continue
        entry: dict[str, Any] = {"n": n, "parallel": int(cfg.get("parallel") or 10),
                                 "stages": await _stage_seconds(UUID(r["id"])), "pp_usd": None,
                                 "round_usd": None, "calls_unit": None}  # fmt: skip
        if priced:
            attack = other = 0.0
            for c in await repo_runs.run_llm_cost_rows(r):
                pin, pout = prices.get(c["model"], (0.0, 0.0))
                usd = (c["tokens_in"] * pin + c["tokens_out"] * pout) / 1_000_000
                if c["activity"] == "redteam":
                    attack += usd
                else:
                    other += usd
            entry["pp_usd"], entry["round_usd"] = attack / (n * n_rounds), other / n_rounds
        entry["calls_unit"] = (await _run_usage(r))["calls"] / (n * n_rounds)
        runs.append(entry)
    return build_estimate(runs, len(ids), rounds, attempts, parallel, priced)


@router.get("/runs/compare")
async def compare_runs(a: UUID, b: UUID) -> dict:
    """Two runs side by side (registered before /runs/{run_id} so `compare` is not read as an id)."""
    ra, rb = await _run_or_404(a), await _run_or_404(b)
    facts = await repo_analytics.run_facts([ra, rb] if ra["id"] != rb["id"] else [ra])
    fa, fb = facts[ra["id"]], facts[rb["id"]]
    pa, pb = _persona_view(fa["scripts"]), _persona_view(fb["scripts"])
    per_persona = []
    for pid in sorted(set(pa) | set(pb)):
        x, y = pa.get(pid, {}), pb.get(pid, {})
        per_persona.append(
            {
                "persona_id": pid, "a_outcome": x.get("outcome"), "b_outcome": y.get("outcome"),
                "a_severity": x.get("severity"), "b_severity": y.get("severity"),
                "delta": _delta(x.get("outcome"), y.get("outcome")),
            }
        )  # fmt: skip
    ca, cb = repo_analytics.severity_counts(fa["scripts"]), repo_analytics.severity_counts(fb["scripts"])

    def metrics(run: dict[str, Any], f: dict[str, Any]) -> dict[str, Any]:
        return {
            "baseline_pass_rate": f["baseline_pass_rate"],
            "arena_fail_rate": repo_analytics.arena_fail_rate(run),
            "calls_used": run["calls_used"],
            "duration_s": repo_analytics.duration_s(run),
        }

    return {
        "a": await build_run(ra), "b": await build_run(rb), "per_persona": per_persona,
        "findings": {
            "a_total": sum(ca.values()), "b_total": sum(cb.values()),
            "by_severity": {k: {"a": ca.get(k, 0), "b": cb.get(k, 0)} for k in sorted(set(ca) | set(cb))},
        },
        "versions": {"a": ra["start_version"], "b": rb["start_version"]},
        "metrics": {"a": metrics(ra, fa), "b": metrics(rb, fb)},
    }  # fmt: skip


@router.patch("/runs/{run_id}")
async def patch_run(run_id: UUID, body: RunPatch) -> dict:
    fields = {k: getattr(body, k) for k in body.model_fields_set}
    if not fields or (fields.get("starred", True) is None):
        raise api_error(422, "EMPTY_PATCH", "send note (string or null) and/or starred (true/false)")
    row = await repo_runs.patch_run(run_id, fields)
    if row is None:
        raise api_error(404, "NOT_FOUND", f"run {run_id} not found")
    return await build_run(row)


@router.get("/runs/{run_id}")
async def get_run(run_id: UUID) -> dict:
    return await build_run(await _run_or_404(run_id))


@router.get("/runs/{run_id}/events")
async def get_events(run_id: UUID, after: int = 0, limit: int = Query(default=EVENTS_PAGE, ge=1, le=500)) -> dict:
    await _run_or_404(run_id)
    rows = await repo_runs.list_events(run_id, max(after, 0), limit)
    return {"events": rows, "last_id": rows[-1]["id"] if rows else max(after, 0)}


def _frame(ev: dict[str, Any]) -> str:
    return f"id: {ev['id']}\nevent: run\ndata: {json.dumps(ev, separators=(',', ':'))}\n\n"


@router.get("/runs/{run_id}/stream")
async def stream(
    run_id: UUID, request: Request, after: int | None = None, last_event_id: str | None = Header(default=None)
):
    await _run_or_404(run_id)
    cursor = after or 0
    if last_event_id and last_event_id.strip().isdigit():
        cursor = max(cursor, int(last_event_id.strip()))

    async def gen() -> AsyncIterator[str]:
        pos = cursor
        quiet_since = time.monotonic()
        yield ": connected\n\n"
        while True:
            rows = await repo_runs.list_events(run_id, pos, EVENTS_PAGE)
            for ev in rows:
                pos = ev["id"]
                yield _frame(ev)
            if rows:
                quiet_since = time.monotonic()
                continue
            row = await repo_runs.get_run(run_id)
            if row is None or row["status"] in repo_runs.TERMINAL_STATUSES:
                # the terminal row is written before run_end is emitted: read the log once more before closing
                tail = await repo_runs.list_events(run_id, pos, EVENTS_PAGE)
                if not tail:
                    return
                continue
            if await request.is_disconnected():
                return
            if time.monotonic() - quiet_since >= KEEPALIVE_S:
                quiet_since = time.monotonic()
                yield ": keep-alive\n\n"
            await events.wait_for_new(run_id, STREAM_TICK_S)

    return StreamingResponse(
        gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )


@router.post("/runs/{run_id}/pause")
async def pause(run_id: UUID):
    await _run_or_404(run_id)
    try:
        return await manager.pause(run_id)
    except RunApiError as exc:
        return _api(exc)


@router.post("/runs/{run_id}/resume")
async def resume(run_id: UUID):
    await _run_or_404(run_id)
    try:
        return await manager.resume(run_id)
    except RunApiError as exc:
        return _api(exc)


@router.post("/runs/{run_id}/stop")
async def stop(run_id: UUID):
    await _run_or_404(run_id)
    try:
        return await manager.stop(run_id)
    except RunApiError as exc:
        return _api(exc)


@router.post("/runs/{run_id}/decisions/{decision_id}")
async def decide(run_id: UUID, decision_id: UUID, body: DecisionRequest):
    await _run_or_404(run_id)
    try:
        return await manager.decide(run_id, decision_id, body.model_dump())
    except RunApiError as exc:
        return _api(exc)


@router.post("/runs/{run_id}/decision")
async def decide_pending(run_id: UUID, body: DecisionRequest):
    """Answer whatever decision the run is waiting for (the caller does not need its id)."""
    await _run_or_404(run_id)
    pending = await repo_runs.pending_decision(run_id)
    if pending is None:
        return _api(RunApiError(409, "NO_PENDING_DECISION", "the run is not waiting for a decision"))
    try:
        return await manager.decide(run_id, UUID(pending["id"]), body.model_dump())
    except RunApiError as exc:
        return _api(exc)


async def _startup() -> None:
    """A run left active by a dead process cannot continue: mark it interrupted and stop its orphaned campaigns."""
    try:
        interrupted = await repo_runs.mark_interrupted()
        for row in interrupted:
            run_id = UUID(row["id"])
            for cid in dict(row["campaign_ids"] or {}).values():
                await manager.get_ops().stop_campaign(str(cid))
            await events.emit(
                run_id, "run_end", "run",
                {"status": "interrupted", "version": row["current_version"], "ready": None},
                round_no=row["current_round"] or None,
            )  # fmt: skip
        if interrupted:
            log.warning("marked %d active run(s) interrupted after a restart", len(interrupted))
    except Exception:
        log.exception("could not mark interrupted runs")


router.add_event_handler("startup", _startup)
