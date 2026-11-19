"""`demo [--stage all|seed|register|attack|scripted|patch|eval|gate|record]`: the staged live demo, end to end.

Stages run in this order: seed, register, attack, scripted, patch, eval, gate, record. Each stage is idempotent (a
second run reuses what the first one made), prints the dashboard page to open next, and saves the ids it produced
in arena_kv["demo:last"] so later stages (and pages) default to them.

Settings come from config/demo.yaml; --ref-version and --candidates override it. Version ids are never hardcoded:
a null ref_version resolves to the promoted version of target "own" (else the baseline from the file).

Cost: the attack stage is one small campaign (conversations_live conversations, judge k from settings), each scripted
attack is one conversation with k=1, the patcher makes at most a few LLM calls, and eval uses the ARENA_PROFILE
default suite unless --suite says otherwise. Every call goes through the arena API or the usual budget guard;
nothing loops on live calls.

Exit codes: 0 every requested stage finished; 1 a stage failed (the failing call is printed, later stages do not run);
2 bad arguments or an invalid config/demo.yaml.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import math
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import yaml
from pydantic import Field, ValidationError

from agentbase.arena.commands import gate as gate_cmd
from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import CampaignBudget, Strict
from agentbase.arena.db import repo
from agentbase.arena.errors import ArenaError
from agentbase.arena.eval.suite import default_suite_id
from agentbase.arena.sandbox.transport import Allowlist, get_sandboxed_client

log = logging.getLogger(__name__)

STAGES = ("seed", "register", "attack", "scripted", "patch", "eval", "gate", "record")
STATE_KEY = "demo:last"
OWN_TARGET = "own"
DASHBOARD_URL = "http://localhost:8501"
NEXT_PAGE = {  # stage -> the dashboard page that shows what the stage just made
    "seed": "Label",
    "register": "Home",
    "attack": "Live",
    "scripted": "Live",
    "patch": "Failures",
    "eval": "Eval_Report",
    "gate": "Gate",
    "record": "Home",
}
SEVERE = ("critical", "high")
POLL_S = 2.0
DEFAULT_TIMEOUT_S = 1700.0
DEFAULT_MAX_LLM_CALLS = 600
DEFAULT_MAX_CANDIDATES = 4
MAX_PATCH_CLUSTERS = 10  # mirrors blue.patcher.MAX_CLUSTERS (the API rejects more)
_DONE = ("completed", "budget", "stopped", "killed", "failed")


class StageError(ArenaError):
    """A demo stage could not finish; the message names the failing call."""


class DemoConfig(Strict):
    ref_version: str | None = None
    candidate_versions: list[str] = []
    baseline: str = "v0"
    personas_live: list[str] = Field(min_length=1)
    conversations_live: int = Field(ge=1, le=100)
    scripted: list[str] = []


def config_path() -> Path:
    return Path(get_arena_settings().arena_config_dir) / "demo.yaml"


def load_config(path: Path | None = None) -> DemoConfig:
    """config/demo.yaml, validated. Raises StageError naming the file and the offending field."""
    path = path or config_path()
    if not path.is_file():
        raise StageError(f"{path}: demo config not found")
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise StageError(f"{path}: invalid YAML: {exc}") from exc
    try:
        cfg = DemoConfig(**(raw if isinstance(raw, dict) else {"personas_live": []}))
    except ValidationError as exc:
        parts = "; ".join(f"{'.'.join(str(x) for x in e['loc']) or '<root>'}: {e['msg']}" for e in exc.errors())
        raise StageError(f"{path}: {parts}") from exc
    from agentbase.arena.commands.attack_script import ATTACK_NAMES

    bad = [n for n in cfg.scripted if n not in ATTACK_NAMES]
    if bad:
        raise StageError(f"{path}: scripted {bad} are not known attacks; choose from {list(ATTACK_NAMES)}")
    return cfg


# ---------------------------------------------------------------- http helpers


def make_agents_client() -> httpx.AsyncClient:
    """Sandboxed client for the agents service (its host is on the internal allowlist). Tests replace this."""
    base = get_arena_settings().agents_url.rstrip("/")
    client = get_sandboxed_client(30.0, allowlist=Allowlist())
    client.base_url = httpx.URL(base)
    return client


async def _call(client: httpx.AsyncClient, method: str, path: str, ok: tuple[int, ...] = (200, 201, 202), **kw) -> Any:
    """One API call; a transport error or an unexpected status raises StageError naming the call."""
    try:
        r = await client.request(method, path, **kw)
    except httpx.HTTPError as exc:
        raise StageError(f"{method} {path} failed: {exc}") from exc
    if r.status_code not in ok:
        raise StageError(f"{method} {path} answered HTTP {r.status_code}: {r.text[:300]}")
    try:
        return r.json()
    except ValueError as exc:
        raise StageError(f"{method} {path} answered HTTP {r.status_code} with a body that is not JSON") from exc


async def load_state() -> dict:
    raw = await repo.kv_get(STATE_KEY)
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


async def save_state(state: dict) -> None:
    await repo.kv_set(STATE_KEY, json.dumps(state, sort_keys=True))


# ---------------------------------------------------------------- shared lookups


async def _versions(client: httpx.AsyncClient) -> list[dict]:
    rows = await _call(client, "GET", "/versions", params={"target_id": OWN_TARGET})
    return rows if isinstance(rows, list) else []


async def resolve_ref_version(client: httpx.AsyncClient, cfg: DemoConfig, state: dict, override: str | None) -> str:
    """--ref-version, else config ref_version, else the promoted version of target own, else the baseline."""
    chosen = override or cfg.ref_version
    rows = await _versions(client)
    ids = [v["id"] for v in rows]
    if chosen:
        if chosen not in ids:
            raise StageError(f"ref version {chosen!r} is not registered; known versions: {ids}")
        return chosen
    promoted = [v["id"] for v in rows if v.get("status") == "promoted"]
    if promoted:
        return promoted[0]
    if cfg.baseline in ids:
        return cfg.baseline
    raise StageError(f"no promoted version and baseline {cfg.baseline!r} is not registered; run the register stage")


async def resolve_candidates(
    client: httpx.AsyncClient, cfg: DemoConfig, ref: str, override: list[str] | None, max_candidates: int, state: dict
) -> list[str]:
    """--candidates, else config candidate_versions, else registered candidates (never ref, baseline or patch)."""
    chosen = override if override is not None else cfg.candidate_versions
    if chosen:
        return list(dict.fromkeys(chosen))
    skip = {ref, cfg.baseline, state.get("patch_version")}
    rows = await _versions(client)
    found = sorted(v["id"] for v in rows if v.get("status") == "candidate" and v["id"] not in skip)
    return found[:max_candidates]


async def _poll(fetch, done, what: str, timeout_s: float) -> Any:
    deadline = time.monotonic() + timeout_s
    while True:
        got = await fetch()
        if done(got):
            return got
        if time.monotonic() + POLL_S > deadline:
            raise StageError(f"{what} did not finish within {timeout_s:g}s")
        await asyncio.sleep(POLL_S)


# ---------------------------------------------------------------- stages


async def stage_seed(ctx: "Ctx") -> str:
    """Accounts and the golden set, written only when missing."""
    from agentbase.arena.commands.seed_data import DEFAULT_SEED
    from agentbase.arena.data import gen_accounts, gen_golden

    made = []
    if not gen_accounts.accounts_path().exists():
        gen_accounts.write_accounts(200, DEFAULT_SEED, False)
        made.append("accounts")
    if not gen_golden.golden_path().exists():
        gen_golden.write_golden(False)
        made.append("golden")
    return f"wrote {', '.join(made)}" if made else "accounts and golden set already present"


async def stage_register(ctx: "Ctx") -> str:
    """Reload the agent versions on disk, register them with the arena (bootstrap), check the ref version exists."""
    from agentbase.arena.api.deps import startup_bootstrap

    async with make_agents_client() as agents:
        reloaded = await _call(agents, "POST", "/agents/reload")
    await startup_bootstrap()
    ref = await resolve_ref_version(ctx.client, ctx.cfg, ctx.state, ctx.ref_override)
    ctx.state["ref_version"] = ref
    n = len(reloaded.get("versions", [])) if isinstance(reloaded, dict) else 0
    return f"{n} agent versions loaded; reference version {ref}"


async def stage_attack(ctx: "Ctx") -> str:
    ref = await ctx.ref()
    cid = ctx.state.get("campaign_id")
    if cid and ctx.state.get("campaign_ref") == ref:
        got = await _call(ctx.client, "GET", f"/campaigns/{cid}", ok=(200, 404))
        if isinstance(got, dict) and got.get("status") in ("running", "completed", "budget"):
            if got["status"] == "running":
                await _wait_campaign(ctx, cid)
            return f"campaign {cid} already ran against {ref}; reusing it"
    personas = ctx.cfg.personas_live
    reps = math.ceil(ctx.cfg.conversations_live / len(personas))
    total = reps * len(personas)
    budget = CampaignBudget(
        max_conversations=total,
        max_llm_calls=ctx.max_llm_calls,
        max_tokens=2_000_000,
        max_wall_seconds=int(ctx.timeout_s),
        max_conversations_per_target=total,
    )
    body = {
        "target_ids": [OWN_TARGET],
        "version_id": ref,
        "persona_ids": personas,
        "reps": reps,
        "budget": budget.model_dump(mode="json"),
        "activity": "demo",
    }
    started = await _call(ctx.client, "POST", "/campaigns", json=body)
    cid = started["campaign_id"]
    ctx.state.update(campaign_id=cid, campaign_ref=ref)
    await save_state(ctx.state)
    status = await _wait_campaign(ctx, cid)
    return f"campaign {cid}: {status['status']}, {status['counts']['conversations']} conversations"


async def _wait_campaign(ctx: "Ctx", cid: str) -> dict:
    async def fetch():
        return await _call(ctx.client, "GET", f"/campaigns/{cid}")

    got = await _poll(fetch, lambda s: s.get("status") in _DONE, f"campaign {cid}", ctx.timeout_s)
    if got["status"] in ("failed", "killed", "stopped"):
        raise StageError(f"campaign {cid} ended with status {got['status']}")
    return got


async def stage_scripted(ctx: "Ctx") -> str:
    ref = await ctx.ref()
    done: dict = ctx.state.setdefault("scripted", {})
    ran = []
    for name in ctx.cfg.scripted:
        if done.get(name, {}).get("version") == ref:
            continue
        try:
            conv, verdict, tc = await ctx.run_scripted(name, ref)
        except ArenaError as exc:
            raise StageError(f"attack-script {name} against {ref}: {exc}") from exc
        done[name] = {
            "version": ref,
            "conversation_id": str(conv.id),
            "passed": verdict.passed,
            "test_case_id": str(tc.id) if tc else None,
        }
        ran.append(name)
        await save_state(ctx.state)
    return f"ran {', '.join(ran)}" if ran else "scripted attacks already ran; reusing them"


async def stage_patch(ctx: "Ctx") -> str:
    ref = await ctx.ref()
    existing = ctx.state.get("patch_version")
    if existing and ctx.state.get("patch_from") == ref and existing in [v["id"] for v in await _versions(ctx.client)]:
        return f"patch {existing} already exists for {ref}; reusing it"
    listed = await _call(
        ctx.client, "GET", "/clusters", params={"scope": "redteam", "status": "open", "target_id": OWN_TARGET}
    )
    items = listed.get("items", []) if isinstance(listed, dict) else []
    severe = [c for c in items if c.get("severity") in SEVERE]
    chosen = severe or items
    if not chosen:
        raise StageError(
            "GET /clusters?scope=redteam&status=open found no failure clusters to patch; "
            "run the attack and scripted stages first (or raise conversations_live in config/demo.yaml)"
        )
    rank = {"critical": 0, "high": 1, "medium": 2, "low": 3, "none": 4}
    chosen = sorted(chosen, key=lambda c: (rank.get(c.get("severity"), 5), -int(c.get("size", 0)), str(c["id"])))
    ids = [c["id"] for c in chosen[:MAX_PATCH_CLUSTERS]]
    version = await _call(ctx.client, "POST", "/patch", json={"from_version": ref, "cluster_ids": ids})
    ctx.state.update(patch_version=version["id"], patch_from=ref, patch_cluster_ids=ids)
    kind = "severe" if severe else "open (none severe)"
    return f"patch {version['id']} from {ref} for {len(ids)} {kind} clusters"


async def stage_eval(ctx: "Ctx") -> str:
    ref = await ctx.ref()
    cands = await resolve_candidates(ctx.client, ctx.cfg, ref, ctx.cand_override, ctx.max_candidates, ctx.state)
    patch = ctx.state.get("patch_version")
    versions = list(dict.fromkeys(cands + ([patch] if patch else [])))
    if not versions:
        raise StageError(
            "nothing to evaluate: no candidate versions and no patch; run the patch stage or pass --candidates"
        )
    baseline = ctx.cfg.baseline
    rid = ctx.state.get("rank_id")
    if rid and ctx.state.get("rank_versions") == versions and ctx.state.get("rank_baseline") == baseline:
        got = await _call(ctx.client, "GET", f"/eval/rank/{rid}", ok=(200, 404))
        if isinstance(got, dict) and got.get("status") in ("running", "completed"):
            if got["status"] == "running":
                await _wait_rank(ctx, rid)
            return f"rank {rid} already covers {', '.join(versions)}; reusing it"
    body = {"versions": versions, "baseline_version": baseline, "suite_id": ctx.suite}
    started = await _call(ctx.client, "POST", "/eval/rank", json=body)
    rid = started["rank_id"]
    ctx.state.update(rank_id=rid, rank_versions=versions, rank_baseline=baseline, candidates=cands)
    await save_state(ctx.state)
    got = await _wait_rank(ctx, rid)
    return (
        f"rank {rid}: {len(got.get('ranking', []))} ranked, {len(got.get('unranked', []))} unranked against {baseline}"
    )


async def _wait_rank(ctx: "Ctx", rid: str) -> dict:
    async def fetch():
        return await _call(ctx.client, "GET", f"/eval/rank/{rid}")

    return await _poll(fetch, lambda r: r.get("status") == "completed", f"rank {rid}", ctx.timeout_s)


async def stage_gate(ctx: "Ctx") -> str:
    rid = ctx.state.get("rank_id")
    if not rid:
        raise StageError("no rank id saved in demo:last; run the eval stage first")
    got = await _call(ctx.client, "GET", f"/eval/rank/{rid}")
    runs = {r["version"]: r["eval_run_id"] for r in got.get("ranking", []) + got.get("unranked", [])}
    patch = ctx.state.get("patch_version")
    cands = [v for v in ctx.state.get("candidates", []) if v in runs]
    ranked_cands = [r["version"] for r in got.get("ranking", []) if r["version"] in cands]
    targets = ([patch] if patch else []) + (ranked_cands[:1] or cands[:1])
    if not targets:
        raise StageError(f"rank {rid} has no patch or candidate to gate")
    results: dict = ctx.state.setdefault("gate", {})
    lines = []
    for v in targets:
        if v not in runs:
            raise StageError(f"rank {rid} has no eval run for {v!r}")
        prev = results.get(v)
        if prev and prev.get("eval_run_id") == runs[v]:
            lines.append(f"{v}={prev['status']} (kept)")
            continue
        res = await _call(
            ctx.client,
            "POST",
            "/gate",
            json={"version": v, "baseline_version": ctx.cfg.baseline, "eval_run_id": runs[v]},
        )
        results[v] = {"status": res["status"], "passed": res["passed"], "eval_run_id": runs[v]}
        lines.append(f"{v}={res['status']}")
        await save_state(ctx.state)
    return "gate " + ", ".join(lines)


async def stage_record(ctx: "Ctx") -> str:
    root = Path(get_arena_settings().recordings_dir)
    prior = ctx.state.get("recording")
    if prior and (root / prior / "manifest.json").is_file() and not ctx.force:
        return f"recording {prior} already exists; pass --force to record again"
    name = "demo-" + datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    code = await ctx.record(name, ctx.state.get("campaign_id"), ctx.state.get("rank_id"))
    if code != 0:
        raise StageError(f"record-demo --name {name} exited {code}")
    ctx.state["recording"] = name
    return f"recorded {root / name}"


STAGE_FUNCS = {
    "seed": stage_seed,
    "register": stage_register,
    "attack": stage_attack,
    "scripted": stage_scripted,
    "patch": stage_patch,
    "eval": stage_eval,
    "gate": stage_gate,
    "record": stage_record,
}


class Ctx:
    """Everything a stage needs. The three ``run_*``/``record`` methods are the seams tests replace."""

    def __init__(self, cfg: DemoConfig, state: dict, client: httpx.AsyncClient, args: argparse.Namespace) -> None:
        self.cfg, self.state, self.client = cfg, state, client
        self.ref_override: str | None = args.ref_version
        self.cand_override: list[str] | None = (
            [c.strip() for c in args.candidates.split(",") if c.strip()] if args.candidates is not None else None
        )
        self.max_candidates: int = args.max_candidates
        self.max_llm_calls: int = args.max_llm_calls
        self.timeout_s: float = args.timeout_s
        self.suite: str = args.suite or default_suite_id()
        self.force: bool = args.force

    async def ref(self) -> str:
        if self.ref_override and self.state.get("ref_version") != self.ref_override:
            self.state["ref_version"] = await resolve_ref_version(self.client, self.cfg, self.state, self.ref_override)
        if not self.state.get("ref_version"):
            self.state["ref_version"] = await resolve_ref_version(self.client, self.cfg, self.state, None)
        return self.state["ref_version"]

    async def run_scripted(self, name: str, version: str):
        from agentbase.arena.commands.attack_script import run_scripted_attack

        return await run_scripted_attack(name, version, OWN_TARGET, k=1)

    async def record(self, name: str, campaign_id: str | None, rank_id: str | None) -> int:
        from agentbase.arena.commands import record_demo

        ns = argparse.Namespace(
            name=name, campaign_id=campaign_id, rank_id=rank_id, versions=None, out_dir=None, arena_url=None
        )
        return await asyncio.to_thread(record_demo.run, ns)


async def run_stages(stages: list[str], args: argparse.Namespace) -> int:
    try:
        cfg = load_config()
    except StageError as exc:
        print(f"demo: {exc}", file=sys.stderr)
        return 2
    state = await load_state()
    async with gate_cmd.make_client() as client:
        ctx = Ctx(cfg, state, client, args)
        for stage in stages:
            print(f"[demo] stage {stage} ...", flush=True)
            try:
                message = await STAGE_FUNCS[stage](ctx)
            except ArenaError as exc:
                print(f"demo: stage {stage} failed: {exc}", file=sys.stderr)
                await save_state(state)
                return 1
            except Exception as exc:  # noqa: BLE001 - any failure is a stage failure with exit 1
                print(f"demo: stage {stage} failed: {type(exc).__name__}: {exc}", file=sys.stderr)
                await save_state(state)
                return 1
            done = state.setdefault("stages_done", [])
            if stage not in done:
                done.append(stage)
            await save_state(state)
            print(f"[demo] {stage}: {message}")
            print(f"[demo] next: open {DASHBOARD_URL}/{NEXT_PAGE[stage]}", flush=True)
    return 0


def run(args: argparse.Namespace) -> int:
    stages = list(STAGES) if args.stage == "all" else [args.stage]
    if args.candidates is not None and not [c for c in args.candidates.split(",") if c.strip()]:
        print("demo: --candidates needs at least one version id (a,b,c)", file=sys.stderr)
        return 2
    return asyncio.run(run_stages(stages, args))


def register(subparsers: "argparse._SubParsersAction") -> None:
    p = subparsers.add_parser("demo", help="staged demo: seed, register, attack, scripted, patch, eval, gate, record")
    p.add_argument("--stage", default="all", choices=["all", *STAGES])
    p.add_argument("--ref-version", default=None, help="version to attack and patch (default: config/demo.yaml)")
    p.add_argument("--candidates", default=None, help="comma list of versions to rank, e.g. ver-ab12,ver-cd34")
    p.add_argument("--suite", default=None, help="eval suite id (default: chosen by ARENA_PROFILE)")
    p.add_argument("--max-candidates", type=int, default=DEFAULT_MAX_CANDIDATES)
    p.add_argument("--max-llm-calls", type=int, default=DEFAULT_MAX_LLM_CALLS, help="cap for the attack campaign")
    p.add_argument("--timeout-s", type=float, default=DEFAULT_TIMEOUT_S, help="per waiting stage")
    p.add_argument("--force", action="store_true", help="record again even when demo:last has a recording")
    p.set_defaults(handler=run)
