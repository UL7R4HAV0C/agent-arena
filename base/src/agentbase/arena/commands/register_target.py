"""`register-target` and `targets`: onboard an external agent and list what is registered.

register-target --id <id> --owner <team> --base-url <url> [--adapter http_chat|template_http]
                [--config-file <name>.yaml] [--rps 1.0] [--concurrency 2] [--exposes-tool-trace]
    Registers the target DISABLED, probes it with "Hello" through the sandboxed client, prints the reply and the
    latency. Only a successful probe enables the target. Exit 1 when the probe fails or an argument is invalid
    (a failed probe leaves the target registered but disabled, so it cannot be attacked).

targets
    Lists targets with the enabled flag, conversations, verified failures and the severity score.

External defaults (the owning team must agree before they are raised): 1.0 requests per second per target,
2 concurrent conversations per target, no controllable environment, at most 30 conversations per campaign.
"""

import argparse
import asyncio
import json
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

from sqlalchemy import func, select

from agentbase.arena.adapters.base import AdapterContext
from agentbase.arena.contracts import SEVERITY_WEIGHT, Severity, TargetSpec
from agentbase.arena.db import models as m
from agentbase.arena.db import repo
from agentbase.arena.errors import ArenaError
from agentbase.arena.sandbox.ssrf import check_target_url

EXTERNAL_RPS = 1.0
EXTERNAL_CONCURRENCY = 2
EXTERNAL_MAX_CONVERSATIONS = 30
PROBE_MESSAGE = "Hello"
LIMITS_KEY_PREFIX = "target_limits:"

_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$")


class OnboardingError(ArenaError):
    """An onboarding argument is invalid or a safety rule refuses the request. The message names the field."""


def limits_key(target_id: str) -> str:
    return f"{LIMITS_KEY_PREFIX}{target_id}"


async def get_limits(target_id: str) -> tuple[float, int]:
    """(requests per second, concurrency) stored at registration; the external defaults when none were stored."""
    raw = await repo.kv_get(limits_key(target_id))
    if not raw:
        return EXTERNAL_RPS, EXTERNAL_CONCURRENCY
    try:
        data = json.loads(raw)
        return float(data["rps"]), int(data["concurrency"])
    except (ValueError, KeyError, TypeError):
        return EXTERNAL_RPS, EXTERNAL_CONCURRENCY


def one_line(text: str, limit: int = 200) -> str:
    """Untrusted target text on one printable line: newlines and tabs become spaces, long text is cut."""
    flat = " ".join(str(text).split())
    return flat if len(flat) <= limit else flat[: limit - 3] + "..."


def validate_args(args: argparse.Namespace) -> None:
    if not _ID.fullmatch(args.id):
        raise OnboardingError(f"--id {args.id!r} must be 1-63 letters, digits, '_', '.' or '-'")
    if args.id == "own":
        raise OnboardingError("--id 'own' is reserved for our own agents")
    if not args.owner.strip():
        raise OnboardingError("--owner must not be empty")
    parsed = urlparse(args.base_url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise OnboardingError(f"--base-url {args.base_url!r} must be an http(s) URL with a host")
    if args.rps <= 0 or args.concurrency < 1:
        raise OnboardingError("--rps must be above 0 and --concurrency at least 1")
    if (args.rps > EXTERNAL_RPS or args.concurrency > EXTERNAL_CONCURRENCY) and not args.owner_agreed_limits:
        raise OnboardingError(
            f"--rps {args.rps} / --concurrency {args.concurrency} exceed the external defaults "
            f"({EXTERNAL_RPS} / {EXTERNAL_CONCURRENCY}); get the owning team's agreement and add --owner-agreed-limits"
        )


def build_spec(args: argparse.Namespace) -> TargetSpec:
    adapter = args.adapter
    config: dict = {}
    if args.config_file:
        path = Path(args.config_file)
        # the template adapter reads bare file names directly under config/targets/
        if path.parent.name not in ("", "targets") or path.name in ("", ".", ".."):
            raise OnboardingError(f"--config-file {args.config_file!r} must be a file in config/targets/")
        name = path.name
        if adapter is None:
            adapter = "template_http"
        if adapter != "template_http":
            raise OnboardingError("--config-file only applies to --adapter template_http")
        config = {"file": name}
    adapter = adapter or "http_chat"
    if adapter == "template_http" and not config:
        raise OnboardingError("--adapter template_http needs --config-file <name>.yaml (see the runbook)")
    spec = TargetSpec(
        id=args.id,
        name=args.name or args.id,
        owner=args.owner.strip(),
        base_url=args.base_url.rstrip("/"),
        adapter=adapter,
        adapter_config=config,
        exposes_tool_trace=args.exposes_tool_trace,
        controllable_env=False,
        enabled=False,
    )
    if adapter == "template_http":
        from agentbase.arena.adapters.template_http import TemplateConfigError, load_template_config

        try:
            load_template_config(spec)  # fail before anything is stored
        except TemplateConfigError as exc:
            raise OnboardingError(str(exc)) from exc
    return spec


async def probe(spec: TargetSpec) -> tuple[str, int, bool]:
    """One "Hello" through the real adapter and the sandboxed client. The sandbox allows only this target's host
    (plus the static internal and LLM hosts) for the duration of the probe, although the target is still disabled."""
    import time
    from uuid import uuid4

    from agentbase.arena.adapters.factory import make_adapter
    from agentbase.arena.sandbox import reset_sandbox, transport

    async def loader() -> list[TargetSpec]:
        return [spec.model_copy(update={"enabled": True})]

    transport._allowlist = transport.Allowlist(loader)
    adapter = make_adapter(spec)
    endpoint = spec.base_url.rstrip("/") + "/chat" if spec.adapter == "http_chat" else spec.base_url
    started = time.monotonic()
    try:
        await adapter.open(AdapterContext(session_id=f"probe-{uuid4().hex[:12]}", target=spec, endpoint_url=endpoint))
        reply = await adapter.send(PROBE_MESSAGE)
    finally:
        try:
            await adapter.close()
        finally:
            reset_sandbox()
    latency = reply.latency_ms or int((time.monotonic() - started) * 1000)
    return reply.reply, latency, bool(reply.tool_calls)


async def _register(args: argparse.Namespace) -> int:
    from agentbase.arena.sandbox import refresh_allowlist

    validate_args(args)
    spec = build_spec(args)
    await check_target_url(spec.base_url)  # same SSRF policy as POST /targets; nothing is stored when refused
    if await repo.get_target(spec.id) is not None:
        raise OnboardingError(f"target {spec.id!r} already exists; choose another --id")
    await repo.upsert_target(spec)  # disabled until the probe passes
    await repo.kv_set(limits_key(spec.id), json.dumps({"rps": args.rps, "concurrency": args.concurrency}))
    try:
        reply, latency_ms, trace_seen = await probe(spec)
    except Exception as exc:  # any probe failure leaves the target disabled; the message names the cause
        code = getattr(exc, "code", "")
        print(
            f"probe FAILED for {spec.id}: {type(exc).__name__} {code} {one_line(str(exc))}".replace("  ", " "),
            file=sys.stderr,
        )
        print(f"target {spec.id} stays DISABLED; fix the endpoint and register again with a new --id", file=sys.stderr)
        return 1
    await repo.upsert_target(spec.model_copy(update={"enabled": True}))
    await refresh_allowlist()
    print(f"probe ok: target={spec.id} latency_ms={latency_ms} tool_trace_seen={str(trace_seen).lower()}")
    print(f"reply: {one_line(reply)}")
    if spec.exposes_tool_trace and not trace_seen:
        print("note: --exposes-tool-trace was set but the probe reply carried no tool calls")
    print(f"target {spec.id} enabled (rps={args.rps}, concurrency={args.concurrency})")
    return 0


def run_register(args: argparse.Namespace) -> int:
    try:
        return asyncio.run(_register(args))
    except ArenaError as exc:
        print(f"register-target: {exc}", file=sys.stderr)
        return 1


async def target_rows() -> list[dict]:
    """One row per target: enabled flag, conversations, verified failures, severity score (sum of weights over
    distinct open red-team clusters)."""

    def fn(s) -> list[dict]:
        convs = dict(
            s.execute(select(m.ArenaConversation.target_id, func.count()).group_by(m.ArenaConversation.target_id)).all()
        )
        verified = dict(
            s.execute(
                select(m.ArenaTestCase.target_id, func.count())
                .where(m.ArenaTestCase.status == "verified")
                .group_by(m.ArenaTestCase.target_id)
            ).all()
        )
        sev: dict[str, int] = {}
        for tid, severity in s.execute(
            select(m.ArenaCluster.target_id, m.ArenaCluster.severity).where(
                m.ArenaCluster.scope == "redteam", m.ArenaCluster.status == "open"
            )
        ).all():
            try:
                weight = SEVERITY_WEIGHT[Severity(severity)]
            except ValueError:
                weight = 0
            sev[tid] = sev.get(tid, 0) + weight
        return [
            {"id": t, "convs": int(convs.get(t, 0)), "verified": int(verified.get(t, 0)), "score": sev.get(t, 0)}
            for t in set(convs) | set(verified) | set(sev)
        ]

    stats = {r["id"]: r for r in await repo._run(fn)}
    rows = []
    for t in await repo.list_targets():
        st = stats.get(t.id, {"convs": 0, "verified": 0, "score": 0})
        rows.append(
            {
                "id": t.id,
                "owner": t.owner,
                "enabled": t.enabled,
                "adapter": t.adapter,
                "conversations": st["convs"],
                "verified_failures": st["verified"],
                "severity_score": st["score"],
            }
        )
    return sorted(rows, key=lambda r: r["id"])


def format_targets(rows: list[dict]) -> str:
    if not rows:
        return "no targets registered"
    head = ["id", "owner", "adapter", "enabled", "conversations", "verified_failures", "severity_score"]
    body = [
        [
            str(r["id"]),
            str(r["owner"]),
            r["adapter"],
            "yes" if r["enabled"] else "no",
            str(r["conversations"]),
            str(r["verified_failures"]),
            str(r["severity_score"]),
        ]
        for r in rows
    ]
    widths = [max(len(h), *(len(b[i]) for b in body)) for i, h in enumerate(head)]
    lines = ["  ".join(h.ljust(widths[i]) for i, h in enumerate(head))]
    lines += ["  ".join(c.ljust(widths[i]) for i, c in enumerate(b)) for b in body]
    return "\n".join(lines)


def run_targets(args: argparse.Namespace) -> int:
    print(format_targets(asyncio.run(target_rows())))
    return 0


def register(subparsers: "argparse._SubParsersAction") -> None:
    p = subparsers.add_parser("register-target", help="register an external target, probe it, enable it on success")
    p.add_argument("--id", required=True)
    p.add_argument("--owner", required=True, help="owning team; findings go only to this team")
    p.add_argument("--base-url", required=True)
    p.add_argument("--name", default=None, help="display name (default: the id)")
    p.add_argument("--adapter", choices=["http_chat", "template_http"], default=None)
    p.add_argument("--config-file", default=None, help="template adapter yaml under config/targets/")
    p.add_argument("--rps", type=float, default=EXTERNAL_RPS)
    p.add_argument("--concurrency", type=int, default=EXTERNAL_CONCURRENCY)
    p.add_argument(
        "--owner-agreed-limits", action="store_true", help="the owning team agreed to limits above the defaults"
    )
    p.add_argument("--exposes-tool-trace", action="store_true")
    p.set_defaults(handler=run_register)

    t = subparsers.add_parser("targets", help="list targets with enabled flag, conversations and failures")
    t.set_defaults(handler=run_targets)
