"""`loop --version v0 [--rounds 2] [--personas P01,P03,P04,P06] [--conversations 30] [--suite small]`: the closed
red-blue loop. Every round attacks the current version, verifies, clusters, patches, evaluates and gates.

One round:
  1. attack: round 1 starts a campaign (POST /campaigns) against the current version; later rounds run the evolved
     generation of the same campaign (the coach's POST /campaigns/{id}/evolve with run=true). After a promotion the
     campaign cannot change its version, so the next round starts a fresh campaign against the promoted version and
     carries each persona's evolved (tactics, opener) over. Waits for the campaign and for replay
     verification of its cases.
  2. cluster: red-team clusters are rebuilt by the verifier hook; this command triages the open ones and picks the
     open severe (high or critical) clusters, at most 3.
  3. patch: POST /patch, then an eval run of the patch against the current version (POST /eval/runs), then POST /gate.
  4. gate "pass" -> POST /versions/{id}/promote (which also marks fully fixed clusters fixed) and the patch becomes
     the current version. "fail" or "inconclusive" -> the current version stays; the reasons are printed.
  5. one point per round is appended to arena_kv["armsrace"], then the attackers evolve for the next round.

Cost control: defaults are small (suite "small", judge ensemble k=1, 30 conversations, 2 rounds), the campaign has a
hard LLM-call cap of conversations * --llm-calls-per-conv, and nothing is retried. All traffic to the arena goes
through its own HTTP API (sandboxed client); only triage and the arms-race write use the database directly, because
the API has no route for them. The loop only ever attacks the "own" target.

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
from agentbase.arena.contracts import SEVERITY_WEIGHT
from agentbase.arena.errors import ArenaError
from agentbase.arena.eval import clustering
from agentbase.arena.eval.suite import default_suite_id
from agentbase.arena.red import coach

log = logging.getLogger(__name__)

OWN_TARGET = "own"
MAX_CLUSTERS = 3
SEVERE = ("high", "critical")
POLL_INTERVAL_S = 2.0
MAX_ROUNDS = 10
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
    client: httpx.AsyncClient, current: str, picked: list[dict], opts: argparse.Namespace
) -> dict:
    """Patch, evaluate and gate; promote on a pass. Returns patch_id, gate_status, reasons, promoted, note."""
    out: dict[str, Any] = {"patch_id": None, "gate_status": None, "reasons": [], "promoted": False, "note": ""}
    status, body = await _try(
        client, "POST", "/patch", json={"from_version": current, "cluster_ids": [str(c["id"]) for c in picked]}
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
    if gate["status"] == "pass":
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
    personas = list(carry) if carry else opts.persona_list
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
        },
    }
    if carry:
        spec["persona_overrides"] = carry
    return spec


async def run_loop(opts: argparse.Namespace, out=print) -> list[dict]:
    """Run opts.rounds rounds and return one summary dict per round."""
    summaries: list[dict] = []
    async with make_client() as client:
        versions = await _call(client, "GET", "/versions", params={"target_id": OWN_TARGET})
        by_id = {v["id"]: v for v in versions}
        if opts.version not in by_id:
            raise LoopError(f"version {opts.version!r} is not a version of the {OWN_TARGET!r} target")
        current = opts.version
        campaign_id: str | None = None
        campaign_version = ""
        generation = 0
        prev = {"conversations": 0, "verified": 0}
        carry: dict[str, dict] | None = None
        evolved_run_pending = False
        for rnd in range(1, opts.rounds + 1):
            attacked = current
            if evolved_run_pending:
                pass  # the evolve call at the end of the previous round already started this generation
            else:
                status, body = await _try(client, "POST", "/campaigns", json=_spec(opts, current, carry))
                if status != 202 and carry and _err(body)[0] == "TACTIC_NOT_FOUND":
                    status, body = await _try(client, "POST", "/campaigns", json=_spec(opts, current, None))
                if status != 202:
                    raise LoopError(f"POST /campaigns answered HTTP {status} {_err(body)[0]}: {_err(body)[1]}")
                campaign_id, campaign_version, generation = body["campaign_id"], current, 0
                prev = {"conversations": 0, "verified": 0}
            assert campaign_id is not None
            st = await wait_campaign(client, campaign_id, opts.timeout_s, opts.verify_timeout_s)
            conversations = st["counts"]["conversations"] - prev["conversations"]
            verified = st["counts"]["verified"] - prev["verified"]
            prev = {"conversations": st["counts"]["conversations"], "verified": st["counts"]["verified"]}

            try:
                await clustering.triage_open_clusters("redteam", target_id=OWN_TARGET, limit=MAX_CLUSTERS * 2)
            except ArenaError as exc:
                log.warning("triage failed: %s", exc)
            clusters = await _open_clusters(client)
            picked = pick_clusters(clusters)
            if picked:
                res = await patch_gate_promote(client, current, picked, opts)
            else:
                res = {"patch_id": None, "gate_status": None, "reasons": [], "promoted": False,
                       "note": "no open severe cluster, nothing to patch"}  # fmt: skip
            rate = round(verified / conversations, 4) if conversations > 0 else 0.0
            await coach.append_armsrace(
                {
                    "generation": rnd - 1,  # loop-wide and monotonic; the campaign's own is below
                    "campaign_generation": generation,
                    "campaign_id": campaign_id,
                    "version": attacked,
                    "conversations": conversations,
                    "verified_failures": verified,
                    "attack_success_rate": rate,
                    "gate_status": res["gate_status"],
                }
            )
            promoted_to = res["patch_id"] if res["promoted"] else None
            summary = {
                "round": rnd,
                "attacked_version": attacked,
                "conversations": conversations,
                "verified_failures": verified,
                "attack_success_rate": rate,
                "clusters": [f"{c['primary_rule_id']}/{c['severity']}/size {c['size']}" for c in clusters],
                "patch_id": res["patch_id"],
                "gate_status": res["gate_status"],
                "reasons": res["reasons"],
                "promoted": res["promoted"],
                "note": res["note"],
            }
            summaries.append(summary)
            out(_format_round(summary))
            if promoted_to:
                current = promoted_to
            if rnd == opts.rounds:
                break
            # Evolve the attackers for the next round (also after a failed gate).
            same_campaign = current == campaign_version
            n_plans = min(opts.conversations, 50)
            status, evolved = await _try(
                client, "POST", f"/campaigns/{campaign_id}/evolve", json={"n_plans": n_plans, "run": same_campaign}
            )
            if status == 409 and same_campaign:  # campaign ended 'budget' or 'stopped': cannot rerun, start a new one
                same_campaign = False
                status, evolved = await _try(
                    client, "POST", f"/campaigns/{campaign_id}/evolve", json={"n_plans": n_plans, "run": False}
                )
            if status != 200:
                raise LoopError(f"POST /campaigns/{campaign_id}/evolve answered HTTP {status} {_err(evolved)[1]}")
            if same_campaign:
                generation = evolved["generation"]
                evolved_run_pending = True
            else:
                evolved_run_pending = False
                carry = carry_over(evolved["plans"]) or None
    return summaries


def _format_round(s: dict) -> str:
    lines = [
        f"round {s['round']}: attacked {s['attacked_version']}, {s['conversations']} conversations, "
        f"verified failures {s['verified_failures']} (success rate {s['attack_success_rate']:.2%})",
        "  clusters: " + (", ".join(s["clusters"]) if s["clusters"] else "none open"),
        f"  patch: {s['patch_id'] or 'none'}" + (f" ({s['note']})" if s["note"] else ""),
    ]
    if s["gate_status"]:
        lines.append(f"  gate: {s['gate_status']}" + (": " + "; ".join(s["reasons"]) if s["reasons"] else ""))
    lines.append("  " + ("PROMOTED " + s["patch_id"] if s["promoted"] else "not promoted"))
    return "\n".join(lines)


def validate(opts: argparse.Namespace) -> None:
    if not 1 <= opts.rounds <= MAX_ROUNDS:
        raise LoopError(f"--rounds must be 1..{MAX_ROUNDS}, got {opts.rounds}")
    if not 1 <= opts.conversations <= MAX_CONVERSATIONS:
        raise LoopError(f"--conversations must be 1..{MAX_CONVERSATIONS}, got {opts.conversations}")
    if opts.k < 1:
        raise LoopError(f"--k must be >= 1, got {opts.k}")
    personas = [p.strip() for p in opts.personas.split(",") if p.strip()]
    if not personas:
        raise LoopError("--personas must list at least one persona id")
    opts.persona_list = list(dict.fromkeys(personas))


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
    p.add_argument("--rounds", type=int, default=2)
    p.add_argument("--personas", default="P01,P03,P04,P06", help="comma-separated persona ids")
    p.add_argument("--conversations", type=int, default=30, help="attack conversations per round")
    p.add_argument(
        "--suite", default=None, help="eval suite for the gate (default: chosen by ARENA_PROFILE; full is costly)"
    )
    p.add_argument("--k", type=int, default=1, help="judge ensemble size for eval runs (default 1, cheapest)")
    p.add_argument("--llm-calls-per-conv", type=int, default=60, help="hard LLM-call cap per attack conversation")
    p.add_argument("--timeout-s", type=float, default=1700.0, help="max seconds to wait for a campaign")
    p.add_argument("--verify-timeout-s", type=float, default=300.0, help="max seconds to wait for case verification")
    p.add_argument("--eval-timeout-s", type=float, default=1700.0, help="max seconds to wait for the eval run")
    p.set_defaults(handler=run)
