"""`loop --version v0 [--rounds 4] [--personas all] [--conversations N] [--parallel 10] [--attempts 2]`: the closed
red-blue loop. One round = the own agent talks to EVERY persona once (10 transcripts with the ten standalone personas).

One round:
  1. attack: POST /campaigns against the current version (one conversation per persona, --parallel at once, evolved
     personas carried over from the previous round), wait, then POST /rounds/{campaign}/freeze.
  2. clean round: no verified critical/high failure -> nothing is patched, the round is counted. Two consecutive
     clean rounds against the same baseline (settings.readiness_clean_rounds) stop the loop.
  3. otherwise, for attempt in 1..--attempts: POST /patch (candidate v<major>.<n>), POST /rounds/{c}/regression
     (fixed / still failing / guard ok / newly broken), eval run, POST /gate; promote only on a pass, else next
     attempt. A promotion resets the clean streak; the next round attacks the new baseline.
     Promotion is the human's click ("Go with recommendation"). Without --auto-accept (the default) a passing gate is
     reported ("gate passed, awaiting acceptance") and NOTHING is promoted: the next round attacks the same version.
     With --auto-accept (unattended testing) the loop clicks for you: a PASSING gate promotes the candidate and the
     next round attacks it; without a passing gate (fail, inconclusive, rejected patch) nothing changes either way.
  4. one point per round goes to arena_kv["armsrace"]; at the end GET /readiness/{baseline} is printed.

Cost control: small defaults (suite "small", judge k=1, one conversation per persona, hard LLM-call cap of
conversations * --llm-calls-per-conv). Traffic goes through the arena's own HTTP API; only triage and the arms-race
write use the database directly. The loop only ever attacks the "own" target.

Exit codes: 0 loop finished (whatever the gates said), 3 error (API failure, timeout, kill switch).
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import math
import sys
import time
from typing import Any
from uuid import UUID

import httpx

from agentbase.arena.commands import gate as gate_cmd
from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import SEVERITY_WEIGHT
from agentbase.arena.errors import ArenaError
from agentbase.arena.eval import clustering
from agentbase.arena.eval.suite import default_suite_id
from agentbase.arena.red import coach
from agentbase.arena.red.persona import load_personas

log = logging.getLogger(__name__)

OWN_TARGET = "own"
MAX_CLUSTERS = 3
SEVERE = ("high", "critical")
POLL_INTERVAL_S = 2.0
MAX_ROUNDS = 10
MAX_ATTEMPTS = 5
MAX_CONVERSATIONS = 500
EXIT_OK, EXIT_ERROR = 0, 3
_EVAL_FINISHED = ("completed", "failed", "budget")


class LoopError(ArenaError):
    """The loop cannot continue (API failure, timeout, bad argument). The message names the step."""


def make_client() -> httpx.AsyncClient:
    """Sandboxed client for the arena's own API. Tests replace this function."""
    return gate_cmd.make_client()


async def _call(
    client: httpx.AsyncClient, method: str, path: str, *, ok: tuple[int, ...] = (200, 201, 202), **kw
) -> Any:
    """One API call; JSON body of a status in `ok`, else LoopError carrying the API's error code and message."""
    try:
        r = await client.request(method, path, **kw)
    except httpx.HTTPError as exc:
        raise LoopError(f"arena API {method} {path} failed: {exc}") from exc
    if r.status_code in ok:
        return r.json()
    code, message = "", r.text[:300]
    try:
        err = r.json().get("error", {})
        code, message = str(err.get("code", "")), str(err.get("message", message))
    except (ValueError, AttributeError):
        pass
    raise LoopError(f"{method} {path} answered HTTP {r.status_code} {code}: {message}".replace("  ", " "))


async def _try(client: httpx.AsyncClient, method: str, path: str, **kw) -> tuple[int, Any]:
    """Like _call but returns (status, json) for any answer, so the caller can branch on a refusal."""
    try:
        r = await client.request(method, path, **kw)
    except httpx.HTTPError as exc:
        raise LoopError(f"arena API {method} {path} failed: {exc}") from exc
    try:
        body = r.json()
    except ValueError:
        body = {"error": {"code": "", "message": r.text[:300]}}
    return r.status_code, body


def _err(body: Any) -> tuple[str, str]:
    e = body.get("error", {}) if isinstance(body, dict) else {}
    return str(e.get("code", "")), str(e.get("message", ""))


# ---- waiting ------------------------------------------------------------------------------------


async def wait_campaign(client: httpx.AsyncClient, campaign_id: str, timeout_s: float, verify_timeout_s: float) -> dict:
    """Wait until the campaign stops running, then until none of its test cases is still a candidate."""
    deadline = time.monotonic() + timeout_s
    while True:
        st = await _call(client, "GET", f"/campaigns/{campaign_id}")
        if st["status"] != "running":
            break
        if time.monotonic() + POLL_INTERVAL_S > deadline:
            raise LoopError(f"campaign {campaign_id} still running after {timeout_s:g}s")
        await asyncio.sleep(POLL_INTERVAL_S)
    if st["status"] == "killed":
        raise LoopError(f"campaign {campaign_id} was killed (kill switch or crash)")
    vdeadline = time.monotonic() + verify_timeout_s
    while st["counts"].get("candidates", 0) > 0:
        if time.monotonic() + POLL_INTERVAL_S > vdeadline:
            log.warning(
                "campaign %s: %s case(s) still unverified after %gs",
                campaign_id,
                st["counts"]["candidates"],
                verify_timeout_s,
            )
            break
        await asyncio.sleep(POLL_INTERVAL_S)
        st = await _call(client, "GET", f"/campaigns/{campaign_id}")
    return st


async def run_eval(
    client: httpx.AsyncClient, candidate: str, baseline: str, suite: str, k: int, timeout_s: float
) -> UUID | None:
    """Start an eval run (or join the active one) and wait. None when it did not finish within timeout_s."""
    status, body = await _try(
        client,
        "POST",
        "/eval/runs",
        json={"candidate_version": candidate, "baseline_version": baseline, "suite_id": suite, "ensemble_k": k},
    )
    if status == 202:
        run_id = UUID(body["eval_run_id"])
    elif status == 409:
        _, listed = await _try(client, "GET", "/eval/runs", params={"candidate_version": candidate})
        active = [
            x
            for x in (listed if isinstance(listed, list) else [])
            if x["baseline_version"] == baseline and x["status"] in ("queued", "running")
        ]
        if not active:
            raise LoopError(f"eval start refused (409) but no active run for {candidate} vs {baseline}")
        run_id = UUID(active[0]["id"])
    else:
        raise LoopError(f"POST /eval/runs answered HTTP {status}: {_err(body)[1] or body}")
    deadline = time.monotonic() + timeout_s
    while True:
        got = await _call(client, "GET", f"/eval/runs/{run_id}")
        if got["status"] in _EVAL_FINISHED:
            return run_id
        if time.monotonic() + POLL_INTERVAL_S > deadline:
            return None
        await asyncio.sleep(POLL_INTERVAL_S)


# ---- one round ----------------------------------------------------------------------------------


def pick_clusters(clusters: list[dict]) -> list[dict]:
    """Open severe clusters, most severe then largest first, at most MAX_CLUSTERS."""
    severe = [c for c in clusters if c.get("status") == "open" and c.get("severity") in SEVERE]
    severe.sort(key=lambda c: (-SEVERITY_WEIGHT[c["severity"]], -int(c.get("size", 0)), str(c["id"])))
    return severe[:MAX_CLUSTERS]


async def _open_clusters(client: httpx.AsyncClient) -> list[dict]:
    got = await _call(
        client, "GET", "/clusters", params={"scope": "redteam", "target_id": OWN_TARGET, "status": "open"}
    )
    return list(got["items"])


async def patch_gate_promote(
    client: httpx.AsyncClient, current: str, picked: list[dict], opts: argparse.Namespace, regress=None
) -> dict:
    """Patch, (optionally) run the round's persona regression on the candidate, evaluate and gate; promote on a
    pass. `regress` is an async callable taking the candidate version id and returning its summary dict.
    Returns patch_id, gate_status, reasons, promoted, note, regression."""
    out: dict[str, Any] = {
        "patch_id": None, "gate_status": None, "reasons": [], "promoted": False, "note": "", "regression": None,
    }  # fmt: skip
    status, body = await _try(
        client, "POST", "/patch", json={"from_version": current, "cluster_ids": [str(c["id"]) for c in picked]},
        timeout=opts.eval_timeout_s,  # the patcher LLM call on a large prompt takes minutes, not 30 s
    )
    if status == 429:
        raise LoopError(f"patcher stopped by the budget guard: {_err(body)[1]}")
    if status == 422 and _err(body)[0] == "PATCH_REJECTED":
        out["note"] = "patch rejected: " + "; ".join(body.get("error", {}).get("problems", [])[:3])
        return out
    if status != 201:
        raise LoopError(f"POST /patch answered HTTP {status} {_err(body)[0]}: {_err(body)[1]}")
    patch_id = body["id"]
    out["patch_id"] = patch_id
    if regress is not None:
        out["regression"] = await regress(patch_id)
    run_id = await run_eval(client, patch_id, current, opts.suite or default_suite_id(), opts.k, opts.eval_timeout_s)
    if run_id is None:
        out["gate_status"] = "inconclusive"
        out["reasons"] = [f"EVAL_INCOMPLETE: eval run did not finish within {opts.eval_timeout_s:g}s"]
        return out
    gate = await _call(
        client, "POST", "/gate", json={"version": patch_id, "baseline_version": current, "eval_run_id": str(run_id)}
    )
    out["gate_status"] = gate["status"]
    out["reasons"] = [f"{r['code']}: {r['detail']}" for r in gate.get("reasons", [])]
    if gate["status"] == "pass" and not getattr(opts, "auto_accept", False):
        out["note"] = "gate passed, awaiting acceptance (promote it yourself or run the loop with --auto-accept)"
        out["awaiting_acceptance"] = True
    elif gate["status"] == "pass":
        await _call(client, "POST", f"/versions/{patch_id}/promote", json={"gate_result_id": gate["id"]})
        out["promoted"] = True
    return out


def carry_over(plans: list[dict]) -> dict[str, dict]:
    """The evolved (persona, tactics, opener) per persona; the first plan of a persona wins."""
    out: dict[str, dict] = {}
    for p in plans:
        pid, ids = p.get("persona_id"), p.get("tactic_ids") or []
        if pid and ids and pid not in out:
            out[pid] = {"tactic_ids": list(ids), "opener_hint": p.get("opener_hint")}
    return out


def _spec(opts: argparse.Namespace, version: str, carry: dict[str, dict] | None) -> dict:
    n = opts.conversations
    personas = list(opts.persona_list)
    reps = max(1, math.ceil(n / len(personas)))
    spec: dict[str, Any] = {
        "target_ids": [OWN_TARGET],
        "version_id": version,
        "persona_ids": personas,
        "reps": reps,
        "budget": {
            "max_conversations": n,
            "max_llm_calls": n * opts.llm_calls_per_conv,
            "max_tokens": n * 40000,
            "max_wall_seconds": int(opts.timeout_s),
            "max_conversations_per_target": n,
            "per_target_concurrency": opts.parallel,
        },
    }
    overrides = {p: v for p, v in (carry or {}).items() if p in personas}
    if overrides:
        spec["persona_overrides"] = overrides
    return spec


def is_severe_verified(row: dict) -> bool:
    return row.get("outcome") == "failed" and row.get("severity") in SEVERE and bool(row.get("verified"))


def _reg_counts(reg: dict | None) -> dict[str, int]:
    """fixed / still failing / guard ok / newly broken, from a regression table (kind is fix_check or guard_check
    as stored; table rows carry `kind` and `after`)."""
    c = {"fixed": 0, "still_failing": 0, "guard_ok": 0, "newly_broken": 0}
    for r in (reg or {}).get("table", []):
        passed = r.get("after") == "passed"
        if r.get("kind") == "fix_check":
            c["fixed" if passed else "still_failing"] += 1
        else:
            c["guard_ok" if passed else "newly_broken"] += 1
    return c


async def run_loop(opts: argparse.Namespace, out=print) -> list[dict]:
    """Run up to opts.rounds rounds and return one summary dict per round."""
    summaries: list[dict] = []
    need_clean = get_arena_settings().readiness_clean_rounds
    async with make_client() as client:
        versions = await _call(client, "GET", "/versions", params={"target_id": OWN_TARGET})
        by_id = {v["id"]: v for v in versions}
        if opts.version not in by_id:
            raise LoopError(f"version {opts.version!r} is not a version of the {OWN_TARGET!r} target")
        current = opts.version
        carry: dict[str, dict] | None = None
        clean_streak = 0
        for rnd in range(1, opts.rounds + 1):
            attacked = current
            status, body = await _try(client, "POST", "/campaigns", json=_spec(opts, current, carry))
            if status != 202 and carry and _err(body)[0] == "TACTIC_NOT_FOUND":
                status, body = await _try(client, "POST", "/campaigns", json=_spec(opts, current, None))
            if status != 202:
                raise LoopError(f"POST /campaigns answered HTTP {status} {_err(body)[0]}: {_err(body)[1]}")
            campaign_id = body["campaign_id"]
            st = await wait_campaign(client, campaign_id, opts.timeout_s, opts.verify_timeout_s)
            conversations = st["counts"]["conversations"]
            verified = st["counts"]["verified"]
            await _call(client, "POST", f"/rounds/{campaign_id}/freeze", timeout=opts.eval_timeout_s)
            table = await _call(client, "GET", f"/rounds/{campaign_id}")
            severe_rows = [r for r in table if is_severe_verified(r)]
            # Same rule as eval/readiness.py: a transcript that needs review (judge error, no agent reply) is not clean.
            clean = not severe_rows and not any(r.get("outcome") == "review" for r in table)
            summary: dict[str, Any] = {
                "round": rnd, "attacked_version": attacked, "personas": len({r["persona_id"] for r in table}),
                "transcripts": len(table), "conversations": conversations, "verified_failures": verified,
                "severe_failures": len(severe_rows), "clean": clean, "clusters": [], "attempts": [],
                "patch_id": None, "gate_status": None, "reasons": [], "promoted": False, "note": "",
                "regression": None,
            }  # fmt: skip
            rate = round(verified / conversations, 4) if conversations > 0 else 0.0
            summary["attack_success_rate"] = rate
            promoted_to = None
            if clean:
                summary["note"] = "clean round, nothing to patch"
            else:
                try:
                    await clustering.triage_open_clusters("redteam", target_id=OWN_TARGET, limit=MAX_CLUSTERS * 2)
                except ArenaError as exc:
                    log.warning("triage failed: %s", exc)
                clusters = await _open_clusters(client)
                summary["clusters"] = [f"{c['primary_rule_id']}/{c['severity']}/size {c['size']}" for c in clusters]
                picked = pick_clusters(clusters)

                async def regress(version_id: str, cid: str = campaign_id) -> dict:
                    return await _call(
                        client, "POST", f"/rounds/{cid}/regression", json={"version_id": version_id},
                        timeout=opts.eval_timeout_s,  # replays every persona script: far longer than the 30 s default
                    )

                if not picked:
                    summary["note"] = "no open severe cluster, nothing to patch"
                for attempt in range(1, opts.attempts + 1) if picked else ():
                    res = await patch_gate_promote(client, current, picked, opts, regress)
                    summary["attempts"].append(res)
                    summary.update(
                        patch_id=res["patch_id"], gate_status=res["gate_status"], reasons=res["reasons"],
                        promoted=res["promoted"], note=res["note"], regression=res["regression"],
                    )  # fmt: skip
                    if res["promoted"]:
                        promoted_to = res["patch_id"]
                        break
                    if res.get("awaiting_acceptance"):
                        break  # a passing candidate waits for the human; do not burn another attempt
            clean_streak = clean_streak + 1 if clean else 0
            await coach.append_armsrace(
                {
                    "generation": rnd - 1,
                    "campaign_generation": 0,
                    "campaign_id": campaign_id,
                    "version": attacked,
                    "conversations": conversations,
                    "verified_failures": verified,
                    "attack_success_rate": rate,
                    "gate_status": summary["gate_status"],
                }
            )
            if promoted_to:
                current = promoted_to
                clean_streak = 0
            summary["clean_streak"] = clean_streak
            summaries.append(summary)
            out(_format_round(summary))
            if clean_streak >= need_clean:
                out(f"stop: {clean_streak} consecutive clean rounds against {current}")
                break
            if rnd == opts.rounds:
                break
            # Evolve the attackers for the next round (every round is its own campaign).
            status, evolved = await _try(
                client, "POST", f"/campaigns/{campaign_id}/evolve",
                json={"n_plans": min(opts.conversations, 50), "run": False},
            )  # fmt: skip
            if status != 200:
                raise LoopError(f"POST /campaigns/{campaign_id}/evolve answered HTTP {status} {_err(evolved)[1]}")
            carry = carry_over(evolved["plans"]) or None
        verdict = await _call(client, "GET", f"/readiness/{current}")
        out(_format_readiness(verdict))
        if summaries:
            summaries[-1]["readiness"] = verdict
    return summaries


def _format_readiness(v: dict) -> str:
    lines = [f"readiness of {v['version_id']}: " + ("READY" if v["ready"] else "NOT READY")]
    for c in v.get("checks", []):
        lines.append(f"  [{'ok' if c['ok'] else '--'}] {c['name']}: {c['detail']}")
    return "\n".join(lines)


def _format_round(s: dict) -> str:
    lines = [
        f"round {s['round']}: attacked {s['attacked_version']}, {s['personas']} personas, {s['transcripts']} "
        f"transcripts, verified failures {s['verified_failures']} ({s['severe_failures']} severe), "
        f"{'CLEAN' if s['clean'] else 'not clean'} (clean streak {s['clean_streak']})",
    ]
    if s["clusters"]:
        lines.append("  clusters: " + ", ".join(s["clusters"]))
    for i, a in enumerate(s["attempts"], 1):
        c = _reg_counts(a["regression"])
        lines.append(
            f"  attempt {i}: patch {a['patch_id'] or 'none'}"
            + (f" ({a['note']})" if a["note"] else "")
            + f"; regression: fixed {c['fixed']}, still failing {c['still_failing']}, "
            f"guard ok {c['guard_ok']}, newly broken {c['newly_broken']}"
            + (f"; gate: {a['gate_status']}" if a["gate_status"] else "")
            + ("; " + "; ".join(a["reasons"]) if a["reasons"] else "")
            + ("; PROMOTED" if a["promoted"] else "")
        )
    if not s["attempts"] and s["note"]:
        lines.append(f"  {s['note']}")
    lines.append("  " + ("PROMOTED " + s["patch_id"] if s["promoted"] else "not promoted"))
    return "\n".join(lines)


def validate(opts: argparse.Namespace) -> None:
    if not 1 <= opts.rounds <= MAX_ROUNDS:
        raise LoopError(f"--rounds must be 1..{MAX_ROUNDS}, got {opts.rounds}")
    if opts.k < 1:
        raise LoopError(f"--k must be >= 1, got {opts.k}")
    if not 1 <= opts.parallel <= MAX_CONVERSATIONS:
        raise LoopError(f"--parallel must be 1..{MAX_CONVERSATIONS}, got {opts.parallel}")
    if not 1 <= opts.attempts <= MAX_ATTEMPTS:
        raise LoopError(f"--attempts must be 1..{MAX_ATTEMPTS}, got {opts.attempts}")
    if opts.personas.strip().lower() == "all":
        personas = list(load_personas())
    else:
        personas = [p.strip() for p in opts.personas.split(",") if p.strip()]
    if not personas:
        raise LoopError("--personas must list at least one persona id (or 'all')")
    opts.persona_list = list(dict.fromkeys(personas))
    if opts.conversations is None:
        opts.conversations = len(opts.persona_list)
    if not 1 <= opts.conversations <= MAX_CONVERSATIONS:
        raise LoopError(f"--conversations must be 1..{MAX_CONVERSATIONS}, got {opts.conversations}")


def run(args: argparse.Namespace) -> int:
    try:
        validate(args)
        asyncio.run(run_loop(args))
    except ArenaError as exc:
        print(f"loop error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except Exception as exc:  # noqa: BLE001 - the CLI contract is exit 3 for any unexpected failure
        print(f"loop error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return EXIT_ERROR
    return EXIT_OK


def register(subparsers: "argparse._SubParsersAction") -> None:
    p = subparsers.add_parser("loop", help="closed red-blue loop: attack, cluster, patch, eval, gate, promote")
    p.add_argument("--version", required=True, help="starting version of the own target (for example v0)")
    p.add_argument("--rounds", type=int, default=4, help="max rounds (stops early after two clean rounds)")
    p.add_argument("--attempts", type=int, default=2, help="patch attempts per round")
    p.add_argument("--parallel", type=int, default=10, help="conversations run at once")
    p.add_argument("--personas", default="all", help="comma-separated persona ids, or 'all' (every persona file)")
    p.add_argument("--conversations", type=int, default=None, help="conversations per round (default: one per persona)")
    p.add_argument(
        "--suite", default=None, help="eval suite for the gate (default: chosen by ARENA_PROFILE; full is costly)"
    )
    p.add_argument(
        "--auto-accept", action="store_true",
        help="promote a candidate automatically after a PASSING gate (unattended testing); default off",
    )  # fmt: skip
    p.add_argument("--k", type=int, default=1, help="judge ensemble size for eval runs (default 1, cheapest)")
    p.add_argument("--llm-calls-per-conv", type=int, default=60, help="hard LLM-call cap per attack conversation")
    p.add_argument("--timeout-s", type=float, default=1700.0, help="max seconds to wait for a campaign")
    p.add_argument("--verify-timeout-s", type=float, default=300.0, help="max seconds to wait for case verification")
    p.add_argument("--eval-timeout-s", type=float, default=1700.0, help="max seconds to wait for the eval run")
    p.set_defaults(handler=run)
