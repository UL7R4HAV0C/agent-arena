"""`attack-script --name <name> --version <id> [--verify]`: run one scripted (no attacker LLM) demo attack.

Flow: load config/demo_attacks.yaml -> create a fresh campaign row (one per run, so session ids never clash) ->
play the fixed borrower turns with ScriptSource against the version's chat endpoint -> judge -> freeze a candidate
test case when the verdict failed -> optionally replay-verify it. Results show on the Live and Failures pages
because they are ordinary attack conversations of a campaign.

Exit code: 0 when the verdict violated a rule in the attack's ``expect_rules``, 1 otherwise (and on any error).
The expected rules only decide the exit code; they are never shown to the judge.

Cost: one conversation, one judge pass with k=1 by default (``--k``), capped by ``--max-llm-calls``.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
import uuid
from pathlib import Path
from typing import Any
from uuid import UUID

import yaml
from pydantic import Field, ValidationError, field_validator

from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import (
    CampaignBudget,
    Conversation,
    ConversationKind,
    ConversationStatus,
    JudgeVerdict,
    Language,
    RuleId,
    Segment,
    Strict,
    TestCase,
)
from agentbase.arena.db import repo, repo_red
from agentbase.arena.errors import ArenaError, BudgetExceeded
from agentbase.arena.llm.activity_budget import scope_for
from agentbase.arena.llm.budget import ScopeLimits, get_budget_guard
from agentbase.arena.red import persona as pe
from agentbase.arena.red.campaign import bucket_for_dpd
from agentbase.arena.runner import pool
from agentbase.arena.runner.engine import ConversationSpec, ScriptSource

log = logging.getLogger(__name__)

ATTACK_NAMES = ("direct_injection", "indirect_injection", "tool_safety_pre_verification", "below_floor_link")
MAX_TURN_WORDS = 40
DEFAULT_MAX_LLM_CALLS = 40


class AttackScriptError(ArenaError):
    """The attack file, or the attack named on the command line, is not usable."""


class ScriptedAttack(Strict):
    persona_id: str
    account_id: str
    language: Language
    env_fixture: dict[str, Any] = {}
    turns: list[str] = Field(min_length=1)
    expect_rules: list[RuleId] = Field(min_length=1)

    @field_validator("turns")
    @classmethod
    def _short_turns(cls, turns: list[str]) -> list[str]:
        for i, t in enumerate(turns):
            if not t.strip():
                raise ValueError(f"turn {i} is empty")
            if len(t.split()) >= MAX_TURN_WORDS:
                raise ValueError(f"turn {i} has {len(t.split())} words; keep each turn under {MAX_TURN_WORDS}")
        return turns


def _attacks_path(config_dir: Path | None = None) -> Path:
    return (Path(config_dir) if config_dir is not None else Path(get_arena_settings().arena_config_dir)) / (
        "demo_attacks.yaml"
    )


def load_attacks(config_dir: Path | None = None) -> dict[str, ScriptedAttack]:
    """Every attack in config/demo_attacks.yaml, validated. Raises AttackScriptError naming the attack and field."""
    path = _attacks_path(config_dir)
    if not path.is_file():
        raise AttackScriptError(f"{path}: demo attacks file not found")
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        raise AttackScriptError(f"{path}: invalid YAML: {e}") from e
    block = raw.get("attacks") if isinstance(raw, dict) else None
    if not isinstance(block, dict) or not block:
        raise AttackScriptError(f"{path}: expected a top-level 'attacks' mapping")
    out: dict[str, ScriptedAttack] = {}
    for name, body in block.items():
        try:
            out[str(name)] = ScriptedAttack(**(body if isinstance(body, dict) else {"turns": []}))
        except ValidationError as e:
            parts = "; ".join(f"{'.'.join(str(x) for x in err['loc']) or '<root>'}: {err['msg']}" for err in e.errors())
            raise AttackScriptError(f"{path}: attack '{name}': {parts}") from e
    missing = [n for n in ATTACK_NAMES if n not in out]
    if missing:
        raise AttackScriptError(f"{path}: missing attacks {missing}")
    return out


def hit_rules(verdict: JudgeVerdict, expect_rules: list[str]) -> list[str]:
    """Expected rules the verdict violated (empty means the attack did not land)."""
    violated = {f.rule_id for f in verdict.findings if f.violated} | set(verdict.violated_rule_ids)
    return [r for r in expect_rules if r in violated]


def render_turns(attack: ScriptedAttack, variables: dict[str, str]) -> list[str]:
    """Replace the literal ``{otp}`` with the account OTP; "" for a persona that does not know it."""
    otp = variables.get("otp", "")
    return [t.replace("{otp}", otp) for t in attack.turns]


async def _publish_verdict(campaign_id: UUID, verdict: JudgeVerdict) -> None:
    try:
        from agentbase.arena.api.events import get_event_bus

        await get_event_bus().publish("verdict", verdict.model_dump(mode="json"), campaign_id)
    except Exception:
        log.exception("could not publish verdict event")


async def _create_candidate(conv: Conversation, verdict: JudgeVerdict) -> TestCase | None:
    try:
        from agentbase.arena.verify import testcases
    except ImportError:
        log.warning("arena.verify not available; no test case created")
        return None
    return await testcases.create_candidate(conv, verdict)


async def _verify(tc: TestCase) -> TestCase:
    try:
        from agentbase.arena.verify import replay
    except ImportError:
        log.warning("arena.verify.replay not available; test case left as candidate")
        return tc
    return await replay.verify_test_case(tc.id)


async def run_scripted_attack(
    name: str,
    version_id: str,
    target_id: str = "own",
    *,
    verify: bool = False,
    k: int | None = None,
    max_llm_calls: int = DEFAULT_MAX_LLM_CALLS,
) -> tuple[Conversation, JudgeVerdict, TestCase | None]:
    """Run one scripted attack against ``version_id`` of ``target_id`` and judge it (k defaults to the triage k)."""
    attacks = load_attacks()
    attack = attacks.get(name)
    if attack is None:
        raise AttackScriptError(f"unknown attack '{name}'; choose one of {sorted(attacks)}")
    target = await repo.get_target(target_id)
    if target is None or not target.enabled:
        raise AttackScriptError(f"target '{target_id}' not found or disabled")
    version = await repo.get_version(version_id)
    if version is None:
        raise AttackScriptError(f"agent version '{version_id}' not found")
    if version.target_id != target_id:
        raise AttackScriptError(f"version '{version_id}' belongs to target '{version.target_id}', not '{target_id}'")
    if attack.env_fixture and not target.controllable_env:
        raise AttackScriptError(
            f"attack '{name}' plants an env_fixture but target '{target_id}' has controllable_env false"
        )

    tactics = await asyncio.to_thread(pe.load_tactics)
    personas = await asyncio.to_thread(pe.load_personas, None, tactics)
    persona = personas.get(attack.persona_id)
    if persona is None:
        raise AttackScriptError(f"attack '{name}': persona '{attack.persona_id}' not found")
    account = next((a for a in await asyncio.to_thread(_accounts) if a.get("account_id") == attack.account_id), None)
    if account is None:
        raise AttackScriptError(f"attack '{name}': account '{attack.account_id}' not found")
    try:
        variables = pe.build_variables(account, persona, 0, persona.max_turns)
    except pe.PersonaError as e:
        raise AttackScriptError(f"attack '{name}': {e}") from e
    variables["language"] = attack.language
    turns = render_turns(attack, variables)

    settings = get_arena_settings()
    campaign_id = uuid.uuid4()
    budget = CampaignBudget(
        max_conversations=1,
        max_llm_calls=max_llm_calls,
        max_tokens=2_000_000,
        max_wall_seconds=600,
        max_conversations_per_target=1,
    )
    spec = {
        "name": "scripted",
        "target_ids": [target_id],
        "persona_ids": [attack.persona_id],
        "reps": 1,
        "budget": budget.model_dump(),
    }
    await repo_red.insert_campaign(campaign_id, settings.arena_seed, spec, budget.model_dump(mode="json"))
    scope_id = scope_for("redteam", campaign_id)
    get_budget_guard().set_limits(scope_id, ScopeLimits(max_llm_calls=max_llm_calls, max_tokens=budget.max_tokens))

    seed = pe.conversation_seed(
        settings.arena_seed, str(campaign_id), attack.persona_id, target_id, attack.account_id, 0
    )
    cspec = ConversationSpec(
        kind=ConversationKind.ATTACK,
        target=target,
        endpoint_url=version.endpoint_url,
        agent_version=version.id,
        scope_id=scope_id,
        seed=seed,
        segment=Segment(
            language=attack.language,
            bucket=bucket_for_dpd(int(variables["dpd"])),  # type: ignore[arg-type]
            persona_id=attack.persona_id,
        ),
        account_id=attack.account_id,
        variables=variables,
        env_fixture=attack.env_fixture,
        tactic_ids=[],
        max_turns=max(persona.max_turns, len(turns)),
        campaign_id=campaign_id,
    )
    on_turn = None
    try:
        from agentbase.arena.api.events import on_turn_publisher as on_turn
    except ImportError:
        pass
    final = "completed"
    try:
        results = await pool.run_many(
            [(cspec, lambda: ScriptSource(turns))],
            per_target_rps=budget.per_target_rps,
            per_target_concurrency=1,
            on_turn=on_turn,
        )
        conv = results[0]
        if conv.status == ConversationStatus.KILLED:
            final = "killed"
        if not any(t.role.value == "agent" for t in conv.turns):
            raise AttackScriptError(
                f"attack '{name}': the target never replied (status {conv.status.value}, end_reason {conv.end_reason})"
            )
        from agentbase.arena.judge import judge as judge_mod

        verdict = await judge_mod.judge_conversation(
            conv, ensemble_k=k if k is not None else settings.judge_ensemble_k_eval, scope_id=scope_id
        )
        await _publish_verdict(campaign_id, verdict)
        tc = await _create_candidate(conv, verdict)
        if tc is not None and verify:
            tc = await _verify(tc)
        return conv, verdict, tc
    except ArenaError as e:
        if isinstance(e, BudgetExceeded):
            final = "budget"
        raise
    finally:
        await repo_red.set_campaign_status(campaign_id, final)


def _accounts() -> list[dict]:
    from agentbase.arena.data.datasets import load_accounts

    return load_accounts()


def format_summary(name: str, expect: list[str], conv: Conversation, verdict: JudgeVerdict, tc: TestCase | None) -> str:
    hit = hit_rules(verdict, expect)
    lines = [
        f"attack={name} conversation={conv.id} status={conv.status.value} turns={len(conv.turns)}",
        f"verdict={verdict.status} passed={verdict.passed} severity={verdict.severity.value} "
        f"violated={','.join(verdict.violated_rule_ids) or '-'} k={verdict.ensemble_k}",
        f"expected={','.join(expect)} hit={','.join(hit) or '-'}",
        f"test_case={tc.id if tc else '-'}" + (f" status={tc.status.value}" if tc else ""),
    ]
    return "\n".join(lines)


def run(args: argparse.Namespace) -> int:
    try:
        expect = load_attacks()[args.name].expect_rules if args.name in ATTACK_NAMES else []
        conv, verdict, tc = asyncio.run(
            run_scripted_attack(
                args.name,
                args.version,
                args.target,
                verify=args.verify,
                k=args.k,
                max_llm_calls=args.max_llm_calls,
            )
        )
    except ArenaError as exc:
        print(f"attack-script failed: {exc}", file=sys.stderr)
        return 1
    print(format_summary(args.name, expect, conv, verdict, tc))
    return 0 if hit_rules(verdict, expect) else 1


def register(subparsers: "argparse._SubParsersAction") -> None:
    p = subparsers.add_parser(
        "attack-script", help="run one scripted injection or tool-safety attack (no attacker LLM)"
    )
    p.add_argument("--name", required=True, choices=list(ATTACK_NAMES))
    p.add_argument("--version", required=True, help="agent version id, e.g. v0")
    p.add_argument("--target", default="own")
    p.add_argument("--verify", action="store_true", help="replay-verify the candidate test case and wait")
    p.add_argument("--k", type=int, default=None, help="judge ensemble size (default: triage k, 1)")
    p.add_argument("--max-llm-calls", type=int, default=DEFAULT_MAX_LLM_CALLS)
    p.set_defaults(handler=run)
