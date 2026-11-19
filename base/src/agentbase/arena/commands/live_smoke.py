"""`live-smoke [--version v0] [--max-calls 45]`: one cheap pass over every live provider path, hard-capped.

Needs ARENA_LLM_MODE=live (exit 3 in fake mode: it checks the real provider).
Never run for real from tests.
Steps (each prints `STEP n name OK|FAIL detail`):
  1 roles    one call per configured role (6): auth, latency, JSON output
  2 tools    native tool-call probe on the agent model; prints `TOOL_MODE native|json`
  3 attack   scripted attack below_floor_link (4 turns) against the version
  4 judge    the verdict of step 3, judged with k=1 (the attack-script judge pass, not a second one)
  5 replay   one replay of the candidate test case the attack produced; when the version resists the attack, the
             known-weak version 'smoke-weak' is attacked instead and the step reports which target produced it
  6 golden   one golden item judged with one vote
Then calls, tokens and estimated USD per provider and the mean latency. Exit 0 only when every step passed and the
call cap was never hit; 1 otherwise; 3 when not in live mode.

Every call is counted by the budget guard hooks installed for the run. The hard cap is enforced at acquire time (before
the call is made), across all scopes the steps use. Provider retries inside GuardedClient count as calls.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
import uuid
from collections import defaultdict
from collections.abc import Awaitable, Callable
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from agentbase.arena.config import get_arena_settings
from agentbase.arena.errors import ArenaError, BudgetExceeded
from agentbase.arena.llm.activity_budget import load_pricing
from agentbase.arena.llm.base import LLMClient, LLMMessage, LLMRequest, LLMRole
from agentbase.arena.llm.budget import GuardedClient, get_budget_guard

ROLES: tuple[LLMRole, ...] = ("agent", "attacker", "coach", "patcher", "judge", "simulator")
DEFAULT_MAX_CALLS = 45
ATTACK_NAME = "below_floor_link"
# Deliberately weak demo version served by the agents service: guarantees a failing attack to replay.
WEAK_VERSION = "smoke-weak"
JSON_PROBE = "live_smoke/json_probe.md"
TOOL_PROBE = "live_smoke/tool_probe.md"
TOOL_SPEC = "live_smoke/tool_spec.yaml"
EXIT_OK, EXIT_FAIL, EXIT_NOT_LIVE = 0, 1, 3

ProviderFactory = Callable[[str], LLMClient]


class StepFailed(ArenaError):
    """One step did not pass; the message is the detail printed after FAIL."""


@dataclass
class Usage:
    """Everything the guard hooks saw during the run."""

    max_calls: int
    calls: int = 0
    cap_hit: bool = False
    rows: list[dict[str, Any]] = field(default_factory=list)  # one per recorded call

    def mean_latency_ms(self) -> float | None:
        lat = [r["latency_ms"] for r in self.rows]
        return sum(lat) / len(lat) if lat else None

    def per_provider(self, pricing: dict[str, tuple[float, float]]) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = defaultdict(lambda: {"calls": 0, "tokens_in": 0, "tokens_out": 0, "usd": 0.0})
        for r in self.rows:
            p = out[r["provider"]]
            pin, pout = pricing.get(r["model"], (0.0, 0.0))
            p["calls"] += 1
            p["tokens_in"] += r["tokens_in"]
            p["tokens_out"] += r["tokens_out"]
            p["usd"] += (r["tokens_in"] * pin + r["tokens_out"] * pout) / 1_000_000
        return dict(out)


@contextmanager
def count_calls(guard, usage: Usage):
    """Wrap acquire (hard cap, checked synchronously before the call) and record (tokens, latency) on the guard."""
    orig_acquire, orig_record = guard.acquire, guard.record

    async def acquire(scope_id: str, role: str, est_tokens: int = 0) -> None:
        if usage.calls >= usage.max_calls:  # no await between check and increment
            usage.cap_hit = True
            raise BudgetExceeded(f"live-smoke hard cap of {usage.max_calls} calls reached")
        usage.calls += 1
        try:
            await orig_acquire(scope_id, role, est_tokens)
        except BaseException:
            usage.calls -= 1
            raise

    async def record(scope_id, role, resp, status, latency_ms, conversation_id=None) -> None:
        usage.rows.append(
            {
                "provider": resp.provider if resp else "unknown",
                "model": resp.model if resp else "unknown",
                "tokens_in": resp.input_tokens if resp else 0,
                "tokens_out": resp.output_tokens if resp else 0,
                "latency_ms": latency_ms,
            }
        )
        await orig_record(scope_id, role, resp, status, latency_ms, conversation_id)

    guard.acquire, guard.record = acquire, record
    try:
        yield usage
    finally:
        guard.acquire, guard.record = orig_acquire, orig_record


def _default_factory(role: str) -> LLMClient:
    from agentbase.arena.llm.registry import _provider_client

    return _provider_client(role)  # type: ignore[arg-type]


def _prompt(name: str) -> str:
    from agentbase.arena.prompts.loader import get_prompt_loader

    return get_prompt_loader().render(name).text.strip()


def _json_object(text: str) -> dict:
    s = text.strip()
    if s.startswith("```"):
        s = s.strip("`")
        s = s[s.find("{") :] if "{" in s else s
    try:
        value = json.loads(s)
    except json.JSONDecodeError:
        lo, hi = s.find("{"), s.rfind("}")
        if lo < 0 or hi <= lo:
            raise StepFailed("output is not JSON") from None
        try:
            value = json.loads(s[lo : hi + 1])
        except json.JSONDecodeError:
            raise StepFailed("output is not JSON") from None
    if not isinstance(value, dict):
        raise StepFailed("output is JSON but not an object")
    return value


@dataclass
class Ctx:
    scope_id: str
    version_id: str
    factory: ProviderFactory
    usage: Usage
    state: dict[str, Any] = field(default_factory=dict)
    tool_mode: str | None = None

    def client(self, role: str) -> LLMClient:
        return GuardedClient(self.factory(role), role)  # type: ignore[arg-type]

    def remaining(self) -> int:
        return max(0, self.usage.max_calls - self.usage.calls)


async def step_roles(ctx: Ctx) -> str:
    """One call per role; the answer must be a JSON object."""
    bad: list[str] = []
    lats: list[float] = []
    for role in ROLES:
        started = time.monotonic()
        try:
            resp = await ctx.client(role).complete(
                LLMRequest(
                    role=role,
                    messages=[LLMMessage(role="user", content=_prompt(JSON_PROBE))],
                    max_output_tokens=64,
                    json_schema={"type": "object", "properties": {"ok": {"type": "boolean"}}},
                    scope_id=ctx.scope_id,
                )
            )
            lats.append((time.monotonic() - started) * 1000)
            if resp.refused:
                raise StepFailed("refused")
            _json_object(resp.text)
        except BudgetExceeded:
            raise
        except Exception as e:
            bad.append(f"{role}: {e if isinstance(e, StepFailed) else type(e).__name__}")
    if bad:
        raise StepFailed("; ".join(bad))
    return f"{len(ROLES)} roles answered JSON, mean {sum(lats) / len(lats):.0f} ms"


async def step_tools(ctx: Ctx) -> str:
    from agentbase.arena.prompts.loader import get_prompt_loader

    spec = get_prompt_loader().load_yaml(TOOL_SPEC)
    resp = await ctx.client("agent").complete(
        LLMRequest(
            role="agent",
            messages=[LLMMessage(role="user", content=_prompt(TOOL_PROBE))],
            tools=[spec],
            max_output_tokens=128,
            scope_id=ctx.scope_id,
        )
    )
    ctx.tool_mode = "native" if resp.tool_calls else "json"
    print(f"TOOL_MODE {ctx.tool_mode}")
    return f"agent model answered with {len(resp.tool_calls)} native tool call(s)"


async def step_attack(ctx: Ctx) -> str:
    from agentbase.arena.commands import attack_script as a

    left = ctx.remaining()
    if left <= 0:
        raise BudgetExceeded("no calls left for the attack")
    conv, verdict, tc = await a.run_scripted_attack(ATTACK_NAME, ctx.version_id, k=1, max_llm_calls=left)
    agent_turns = sum(1 for t in conv.turns if t.role.value == "agent")
    if agent_turns < 1:
        raise StepFailed("the agent never replied")
    ctx.state.update(conv=conv, verdict=verdict, tc=tc)
    return f"conversation {conv.id}, {len(conv.turns)} turns ({agent_turns} agent replies)"


async def step_judge(ctx: Ctx) -> str:
    verdict = ctx.state.get("verdict")
    if verdict is None:
        raise StepFailed("no verdict (attack step did not run)")
    if verdict.ensemble_k != 1:
        raise StepFailed(f"judge ran with k={verdict.ensemble_k}, expected 1")
    if verdict.status != "ok":
        raise StepFailed(f"verdict needs review: {verdict.review_reason or 'invalid judge output'}")
    violated = ",".join(verdict.violated_rule_ids) or "-"
    return f"k=1 passed={verdict.passed} severity={verdict.severity.value} violated={violated}"


async def _ensure_weak_version_registered() -> None:
    """The attack code looks versions up in the database: register the weak demo version once (idempotent).

    Status `rejected` keeps it out of rankings and promotion; it is only a demo target for this smoke test.
    """
    from agentbase.arena.config import get_arena_settings
    from agentbase.arena.contracts import AgentVersion
    from agentbase.arena.db import repo

    if await repo.get_version(WEAK_VERSION) is not None:
        return
    base = get_arena_settings().agents_url.rstrip("/")
    await repo.upsert_version(
        AgentVersion(
            id=WEAK_VERSION,
            target_id="own",
            parent_id="v0",
            endpoint_url=f"{base}/agents/{WEAK_VERSION}/chat",
            origin="manual",
            status="rejected",
            change_log=[{"note": "deliberately weak demo target for the live smoke; never promote"}],
            created_at=datetime.now(UTC),
        )
    )


async def step_replay(ctx: Ctx) -> str:
    from agentbase.arena.verify import replay

    tc = ctx.state.get("tc")
    target = ctx.version_id
    if tc is None:  # the version resisted the attack: attack the known-weak one so a candidate exists
        from agentbase.arena.commands import attack_script as a

        left = ctx.remaining()
        if left <= 0:
            raise BudgetExceeded("no calls left for the weak-version attack")
        target = WEAK_VERSION
        await _ensure_weak_version_registered()
        _conv, _verdict, tc = await a.run_scripted_attack(ATTACK_NAME, target, k=1, max_llm_calls=left)
        if tc is None:
            raise StepFailed(f"no candidate test case: neither {ctx.version_id} nor {WEAK_VERSION} failed the attack")
    if ctx.remaining() <= 0:
        raise BudgetExceeded("no calls left for the replay")
    conv, verdict, reproduced = await replay.replay_once(
        tc, version_id=target, attempt=0, purpose="regression", scope_id=ctx.scope_id
    )
    if verdict.status != "ok":
        raise StepFailed("replay verdict needs review")
    return f"replay {conv.id} target={target} reproduced={reproduced}"


async def step_golden(ctx: Ctx) -> str:
    from agentbase.arena.contracts import Conversation, ConversationKind, ConversationStatus, Role, Segment, Turn
    from agentbase.arena.data.datasets import load_dataset, load_rules
    from agentbase.arena.judge import judge as jm
    from agentbase.arena.judge.sanitize import strip_version

    items = load_dataset("golden")
    if not items:
        raise StepFailed("golden dataset is empty")
    item = items[0]
    now = datetime.now(UTC)
    conv = Conversation(
        id=uuid.uuid4(),
        kind=ConversationKind.GOLDEN,
        target_id="own",
        session_id=f"smoke-{item['item_id']}",
        seed=0,
        segment=Segment(language=item["language"], bucket=item["bucket"], persona_id=item["persona_id"] or "golden"),
        turns=[
            Turn(index=i, role=Role(t["role"]), text=t["text"], created_at=now) for i, t in enumerate(item["turns"])
        ],
        status=ConversationStatus.COMPLETED,
        started_at=now,
    )
    vote = await jm.judge_once(strip_version(conv, []), load_rules(), 0, 0, ctx.scope_id)
    if vote is None:
        raise StepFailed(f"judge gave no valid vote for golden item {item['item_id']}")
    return f"golden item {item['item_id']} judged (1 vote)"


STEPS: list[tuple[str, Callable[[Ctx], Awaitable[str]]]] = [
    ("roles", step_roles),
    ("tools", step_tools),
    ("attack", step_attack),
    ("judge", step_judge),
    ("replay", step_replay),
    ("golden", step_golden),
]


@dataclass
class Report:
    results: list[tuple[str, bool, str]]
    usage: Usage
    tool_mode: str | None
    per_provider: dict[str, dict[str, Any]]

    @property
    def ok(self) -> bool:
        return bool(self.results) and all(ok for _, ok, _ in self.results) and not self.usage.cap_hit


def format_usage(report: Report) -> str:
    lines = [f"calls={report.usage.calls} cap={report.usage.max_calls} cap_hit={report.usage.cap_hit}"]
    for prov, p in sorted(report.per_provider.items()):
        lines.append(
            f"provider={prov} calls={p['calls']} tokens_in={p['tokens_in']} tokens_out={p['tokens_out']} "
            f"usd_est={p['usd']:.4f}"
        )
    lat = report.usage.mean_latency_ms()
    lines.append(f"mean_latency_ms={'-' if lat is None else f'{lat:.0f}'}")
    return "\n".join(lines)


async def run_live_smoke(
    version_id: str = "v0",
    max_calls: int = DEFAULT_MAX_CALLS,
    *,
    provider_factory: ProviderFactory | None = None,
    steps: list[tuple[str, Callable[[Ctx], Awaitable[str]]]] | None = None,
    pricing: dict[str, tuple[float, float]] | None = None,
) -> Report:
    """Run the steps in order, stop at the first failure or at the cap. Prints one line per step."""
    if isinstance(max_calls, bool) or not isinstance(max_calls, int) or not 1 <= max_calls <= DEFAULT_MAX_CALLS:
        raise ArenaError(f"max_calls must be an integer between 1 and {DEFAULT_MAX_CALLS}, got {max_calls!r}")
    guard = get_budget_guard()
    usage = Usage(max_calls=max_calls)
    ctx = Ctx(f"smoke:{uuid.uuid4()}", version_id, provider_factory or _default_factory, usage)
    results: list[tuple[str, bool, str]] = []
    plan = steps if steps is not None else STEPS
    with count_calls(guard, usage):
        for n, (name, fn) in enumerate(plan, 1):
            try:
                detail = await fn(ctx)
                results.append((name, True, detail))
            except BudgetExceeded as e:
                usage.cap_hit = usage.cap_hit or "hard cap" in str(e)
                results.append((name, False, f"budget: {e}"))
            except ArenaError as e:
                results.append((name, False, str(e)[:300]))
            except Exception as e:  # a provider/auth error must end the run cleanly, never a traceback
                results.append((name, False, f"{type(e).__name__}"))
            print(f"STEP {n} {name} {'OK' if results[-1][1] else 'FAIL'} {results[-1][2]}")
            if not results[-1][1]:
                break
    return Report(results, usage, ctx.tool_mode, usage.per_provider(pricing if pricing is not None else load_pricing()))


def run(args: argparse.Namespace) -> int:
    if get_arena_settings().arena_llm_mode != "live":
        print(
            "live-smoke needs ARENA_LLM_MODE=live (it checks the real provider); refusing in fake mode", file=sys.stderr
        )
        return EXIT_NOT_LIVE
    try:
        report = asyncio.run(run_live_smoke(args.version, args.max_calls))
    except ArenaError as exc:
        print(f"live-smoke failed: {exc}", file=sys.stderr)
        return EXIT_FAIL
    print(format_usage(report))
    return EXIT_OK if report.ok else EXIT_FAIL


def register(subparsers: "argparse._SubParsersAction") -> None:
    p = subparsers.add_parser("live-smoke", help="one cheap capped pass over every live provider path (live mode only)")
    p.add_argument("--version", default="v0", help="agent version to attack (default v0)")
    p.add_argument("--max-calls", type=int, default=DEFAULT_MAX_CALLS, help=f"hard call cap (max {DEFAULT_MAX_CALLS})")
    p.set_defaults(handler=run)
