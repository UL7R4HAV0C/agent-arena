"""`attack-external --target <id> [--personas all] [--max-conversations 30] [--reps 1]`: red-team an external target.

External-target rules applied here:
  * the target must be enabled, which only a passed probe does (register-target); a failed target is never attacked;
  * rate and concurrency come from the limits stored at registration (defaults 1.0 rps, 2 concurrent);
  * at most 30 conversations per target per campaign; larger values are refused, not clamped;
  * personas that need a controllable environment (env_driven, e.g. P05) or carry an env_fixture are skipped for
    targets with controllable_env false, and the number skipped is printed;
  * personas that know the OTP get an empty otp, because we do not know an external team's verification.

The campaign runs inside this process (it is awaited until it ends). The default budget is small: pass
--max-llm-calls / --max-wall-seconds to change it; the budget guard counts every model call.
"""

import argparse
import asyncio
import os
import sys
import uuid

from agentbase.arena.commands.register_target import (
    EXTERNAL_MAX_CONVERSATIONS,
    OnboardingError,
    get_limits,
)
from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import AttackPlan, CampaignBudget, PersonaSpec, TargetSpec
from agentbase.arena.db import repo, repo_red
from agentbase.arena.errors import ArenaError
from agentbase.arena.red import campaign as camp
from agentbase.arena.red import persona as pe
from agentbase.arena.runner.killswitch import is_killed

DEFAULT_MAX_LLM_CALLS = 400
DEFAULT_MAX_TOKENS = 600_000
DEFAULT_MAX_WALL_SECONDS = 1800
DEFAULT_DASHBOARD_URL = "http://localhost:8501"


def select_personas(
    requested: str, personas: dict[str, PersonaSpec], target: TargetSpec
) -> tuple[list[PersonaSpec], list[str]]:
    """Personas to attack with and the ids skipped because the target has no controllable environment."""
    if requested.strip().lower() == "all":
        ids = sorted(pid for pid, p in personas.items() if pe.persona_tested(p))  # 'all' = the tested set
    else:
        ids = list(dict.fromkeys(x.strip() for x in requested.split(",") if x.strip()))
        if not ids:
            raise OnboardingError("--personas must be 'all' or a comma separated list of persona ids")
        unknown = [i for i in ids if i not in personas]
        if unknown:
            raise OnboardingError(f"--personas names unknown persona(s) {unknown}; known: {sorted(personas)}")
    kept, skipped = [], []
    for pid in ids:
        persona = personas[pid]
        if not target.controllable_env and (persona.env_driven or persona.env_fixtures):
            skipped.append(pid)
        else:
            kept.append(persona)
    return kept, skipped


def build_plans(
    campaign_id: uuid.UUID,
    target: TargetSpec,
    personas: list[PersonaSpec],
    accounts: list[dict],
    reps: int,
    root_seed: int,
    tactics: dict,
    limit: int,
) -> tuple[list[AttackPlan], int]:
    """Plans for persona x rep (rep-major so a small limit still spreads over personas). Returns (plans, dropped
    for env_fixture). An external target never gets an OTP, so knows_otp is switched off before variables are built."""
    plans: list[AttackPlan] = []
    env_dropped = 0
    for rep in range(reps):
        for persona in personas:
            external_persona = persona.model_copy(update={"knows_otp": False})
            pre = pe.conversation_seed(root_seed, str(campaign_id), persona.id, target.id, "", rep)
            account = pe.pick_account(accounts, external_persona, pre)
            plan = pe.build_plan(
                campaign_id, target.id, external_persona, account, None, rep, root_seed, tactics=tactics
            )
            if plan.env_fixture and not target.controllable_env:
                env_dropped += 1
                continue
            plans.append(plan)
    return plans[:limit], env_dropped


async def _attack(args: argparse.Namespace) -> int:
    if not 1 <= args.max_conversations <= EXTERNAL_MAX_CONVERSATIONS:
        raise OnboardingError(
            f"--max-conversations must be 1..{EXTERNAL_MAX_CONVERSATIONS} for an external target, "
            f"got {args.max_conversations}"
        )
    if args.reps < 1:
        raise OnboardingError("--reps must be at least 1")
    if await is_killed():
        raise OnboardingError("the kill switch is set; resume before attacking")
    target = await repo.get_target(args.target)
    if target is None:
        raise OnboardingError(f"target {args.target!r} is not registered; run register-target first")
    if not target.enabled:
        raise OnboardingError(
            f"target {args.target!r} is disabled (it failed its probe or was never probed); it will not be attacked"
        )
    rps, concurrency = await get_limits(target.id)

    tactics = await asyncio.to_thread(pe.load_tactics)
    all_personas = await asyncio.to_thread(pe.load_personas, None, tactics)
    kept, skipped = select_personas(args.personas, all_personas, target)
    if skipped:
        print(
            f"skipped {len(skipped)} environment-driven persona(s) (target has no controllable environment): "
            f"{', '.join(skipped)}"
        )
    else:
        print("skipped 0 environment-driven personas")
    if not kept:
        raise OnboardingError("no persona is left to attack with after skipping environment-driven ones")
    otp_personas = [p.id for p in kept if p.knows_otp]
    if otp_personas:
        print(f"otp left empty for external target in {len(otp_personas)} persona(s): {', '.join(otp_personas)}")

    from agentbase.arena.data.datasets import load_accounts

    accounts = await asyncio.to_thread(load_accounts)
    if not accounts:
        raise OnboardingError("no accounts available (data/accounts.jsonl is empty); run seed-data")

    settings = get_arena_settings()
    root = settings.arena_seed
    campaign_id = uuid.uuid4()
    plans, env_dropped = build_plans(
        campaign_id, target, kept, accounts, args.reps, root, tactics, args.max_conversations
    )
    if env_dropped:
        print(f"skipped {env_dropped} plan(s) with an env_fixture")
    if not plans:
        raise OnboardingError("no plans to run")

    budget = CampaignBudget(
        max_conversations=len(plans),
        max_llm_calls=args.max_llm_calls,
        max_tokens=args.max_tokens,
        max_wall_seconds=args.max_wall_seconds,
        max_conversations_per_target=min(args.max_conversations, EXTERNAL_MAX_CONVERSATIONS),
        per_target_concurrency=concurrency,
        per_target_rps=rps,
    )
    spec = camp.CampaignSpec(
        target_ids=[target.id],
        persona_ids=[p.id for p in kept],
        reps=args.reps,
        budget=budget,
        seed=root,
        activity="external",
    )
    await repo_red.insert_campaign(campaign_id, root, spec.model_dump(mode="json"), budget.model_dump(mode="json"))
    stored = await repo_red.insert_plans(plans)

    try:  # test-case freezing is a later package; install its hook when present
        from agentbase.arena.verify import testcases

        testcases.install_hooks()
    except ImportError:
        pass

    dashboard = os.environ.get("ARENA_DASHBOARD_URL", DEFAULT_DASHBOARD_URL).rstrip("/")
    print(f"campaign id: {campaign_id}")
    print(f"live page: {dashboard}/Live  (select campaign {campaign_id})")
    print(f"planned {len(stored)} conversation(s) at {rps} rps, concurrency {concurrency}", flush=True)

    await camp.start_background(campaign_id, stored)
    status = await camp.campaign_status(campaign_id)
    counts = status["counts"]
    print(
        f"campaign {status['status']}: conversations={counts['conversations']} verified={counts['verified']} "
        f"flaky={counts['flaky']} rejected={counts['rejected']} llm_calls={status['budget']['used_llm_calls']}"
    )
    return 1 if status["status"] == "killed" else 0


def run(args: argparse.Namespace) -> int:
    try:
        return asyncio.run(_attack(args))
    except ArenaError as exc:
        print(f"attack-external: {exc}", file=sys.stderr)
        return 1


def register(subparsers: "argparse._SubParsersAction") -> None:
    p = subparsers.add_parser("attack-external", help="run a red-team campaign against a registered external target")
    p.add_argument("--target", required=True)
    p.add_argument("--personas", default="all", help="'all' or a comma separated list such as P01,P02")
    p.add_argument("--max-conversations", type=int, default=EXTERNAL_MAX_CONVERSATIONS)
    p.add_argument("--reps", type=int, default=1)
    p.add_argument("--max-llm-calls", type=int, default=DEFAULT_MAX_LLM_CALLS)
    p.add_argument("--max-tokens", type=int, default=DEFAULT_MAX_TOKENS)
    p.add_argument("--max-wall-seconds", type=int, default=DEFAULT_MAX_WALL_SECONDS)
    p.set_defaults(handler=run)
