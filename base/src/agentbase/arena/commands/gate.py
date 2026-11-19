"""`gate --version X [--baseline B] [--suite NAME] [--run-eval] [--timeout-s 1700]`: promotion gate for a version.

Without --run-eval the gate decides in-process from the newest stored eval run for (version, baseline). With
--run-eval the command talks only to the arena API (arena_url, so a CI runner needs no database): it starts an eval
run through POST /eval/runs, polls it until it is finished or --timeout-s has passed, then asks POST /gate for the
decision on that run. The default suite is chosen by ARENA_PROFILE (lean or full); `--suite NAME` overrides it.

Prints one summary line and the GateResult as JSON.
Exit codes: 0 pass, 1 fail, 2 inconclusive (also when the eval run did not finish in time), 3 error.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
from urllib.parse import urlparse
from uuid import UUID

import httpx

from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import GateResult
from agentbase.arena.errors import ArenaError
from agentbase.arena.eval import gate
from agentbase.arena.sandbox.transport import Allowlist, get_sandboxed_client

EXIT_PASS, EXIT_FAIL, EXIT_INCONCLUSIVE, EXIT_ERROR = 0, 1, 2, 3
POLL_INTERVAL_S = 2.0
_FINISHED = ("completed", "failed", "budget")


class _OwnAPIAllowlist(Allowlist):
    """The sandbox allowlist plus the arena's own API host (arena_url), which this command is allowed to call."""

    def __init__(self, own_url: str) -> None:
        super().__init__()
        self._own = self._hostport(own_url)

    @staticmethod
    def _hostport(url: str) -> tuple[str, int] | None:
        p = urlparse(url)
        if not p.hostname:
            return None
        return p.hostname.lower(), p.port or (443 if p.scheme == "https" else 80)

    def allows(self, url: str) -> bool:
        return self._hostport(url) == self._own or super().allows(url)

    def is_static(self, url: str) -> bool:
        return self._hostport(url) == self._own or super().is_static(url)


def make_client() -> httpx.AsyncClient:
    """Sandboxed client for the arena's own API. Tests replace this function."""
    base = get_arena_settings().arena_url.rstrip("/")
    client = get_sandboxed_client(30.0, allowlist=_OwnAPIAllowlist(base))
    client.base_url = httpx.URL(base)
    return client


class RunTimeout(ArenaError):
    """The eval run did not finish before --timeout-s."""


async def _api(client: httpx.AsyncClient, method: str, path: str, **kw) -> httpx.Response:
    try:
        return await client.request(method, path, **kw)
    except httpx.HTTPError as exc:
        raise ArenaError(f"arena API {method} {path} failed: {exc}") from exc


async def start_and_wait(
    version: str, baseline: str | None, suite: str | None, timeout_s: float, *, poll_s: float = POLL_INTERVAL_S
) -> GateResult:
    """Start an eval run (or join the active one for the pair), wait for it, then POST /gate on it and return the
    GateResult. None for baseline or suite lets the server choose its defaults. Raises RunTimeout on timeout."""
    deadline = time.monotonic() + timeout_s
    body: dict = {"candidate_version": version}
    if baseline is not None:
        body["baseline_version"] = baseline
    if suite is not None:
        body["suite_id"] = suite
    async with make_client() as client:
        r = await _api(client, "POST", "/eval/runs", json=body)
        if r.status_code == 202:
            run_id = UUID(r.json()["eval_run_id"])
        elif r.status_code == 409:  # a run for this pair is already active: wait for it instead of starting another
            listed = await _api(client, "GET", "/eval/runs", params={"candidate_version": version})
            active = [
                x
                for x in listed.json()
                if baseline in (None, x["baseline_version"]) and x["status"] in ("queued", "running")
            ]
            if not active:
                raise ArenaError(f"eval start refused (409) but no active run found for {version} vs {baseline}")
            run_id = UUID(active[0]["id"])
        else:
            raise ArenaError(f"POST /eval/runs answered HTTP {r.status_code}: {r.text[:300]}")
        while True:
            got = await _api(client, "GET", f"/eval/runs/{run_id}")
            if got.status_code != 200:
                raise ArenaError(f"GET /eval/runs/{run_id} answered HTTP {got.status_code}: {got.text[:300]}")
            info = got.json()
            if info["status"] in _FINISHED:
                g = await _api(
                    client,
                    "POST",
                    "/gate",
                    json={
                        "version": version,
                        "baseline_version": info.get("baseline_version") or baseline,
                        "eval_run_id": str(run_id),
                    },
                )
                if g.status_code != 200:
                    raise ArenaError(f"POST /gate answered HTTP {g.status_code}: {g.text[:300]}")
                return GateResult.model_validate(g.json())
            if time.monotonic() + poll_s > deadline:
                raise RunTimeout(f"eval run {run_id} did not finish within {timeout_s:g}s")
            await asyncio.sleep(poll_s)


async def run_async(args: argparse.Namespace) -> int:
    try:
        if args.run_eval:
            result = await start_and_wait(args.version, args.baseline, args.suite, args.timeout_s)
        else:
            result = await gate.decide_gate(args.version, args.baseline, None)
    except RunTimeout as exc:
        print(f"gate inconclusive: {exc}", file=sys.stderr)
        return EXIT_INCONCLUSIVE
    except ArenaError as exc:
        print(f"gate error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    print(f"gate: {result.status} version={result.version} baseline={result.baseline_version} run={result.eval_run_id}")
    print(result.model_dump_json(indent=2))
    return {"pass": EXIT_PASS, "fail": EXIT_FAIL}.get(result.status, EXIT_INCONCLUSIVE)


def run(args: argparse.Namespace) -> int:
    try:
        return asyncio.run(run_async(args))
    except Exception as exc:  # noqa: BLE001 - the CLI contract is exit 3 for any unexpected failure
        print(f"gate error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return EXIT_ERROR


def register(subparsers: "argparse._SubParsersAction") -> None:
    p = subparsers.add_parser("gate", help="promotion gate: exit 0 pass, 1 fail, 2 inconclusive, 3 error")
    p.add_argument("--version", required=True, help="candidate version id")
    p.add_argument(
        "--baseline", default=None, help="baseline version (default: v0 with --run-eval, else the newest stored run)"
    )
    p.add_argument("--suite", default=None, help="suite for --run-eval (default: chosen by ARENA_PROFILE)")
    p.add_argument("--run-eval", action="store_true", help="start an eval run through the API and wait for it")
    p.add_argument("--timeout-s", type=float, default=1700.0, help="max seconds to wait for the eval run")
    p.set_defaults(handler=run)
