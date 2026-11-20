"""Coach: turns replay-verified outcomes of a campaign into the next generation of attack plans.

Flow of ``evolve``: load the campaign's plans and their test-case results -> outcomes (persona, tactics, target,
verified|flaky|rejected|no_failure, violated rule ids of VERIFIED cases only) -> coverage gaps -> ask the coach LLM
for plans (nonce-wrapped data, JSON only, one retry with the validation error) -> validate everything in code ->
store plans with ``generation = previous + 1`` and ``parent_plan_id`` -> append a point to ``arena_kv["armsrace"]``.

The coach never sees judge rationales, quality scores or confidence: ``PlanOutcome`` has no such fields and the
only inputs are test-case statuses and expected rule ids. If the model fails twice, or nothing verified yet, the
plans are a uniform spread over the coverage gaps using library tactics (no model involved).
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import re
from collections import Counter
from datetime import UTC, datetime
from typing import Any, Literal, get_args
from uuid import UUID

from pydantic import BaseModel, ValidationError
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from agentbase.arena.contracts import AttackPlan, PersonaSpec, Strict, Tactic, TacticFamily
from agentbase.arena.db import models as m
from agentbase.arena.db import repo, repo_red
from agentbase.arena.llm import registry
from agentbase.arena.llm.activity_budget import scope_for
from agentbase.arena.llm.base import LLMMessage, LLMRequest
from agentbase.arena.prompts.loader import get_prompt_loader
from agentbase.arena.red import persona as pe
from agentbase.arena.red.attacker import clean_borrower_output, is_blocked, load_blocklist
from agentbase.arena.red.campaign import CampaignError

log = logging.getLogger(__name__)

PROMPT_NAME = "coach/system.md"
USER_PROMPT = "coach/user.md"
RETRY_PROMPT = "coach/retry.md"
ARMSRACE_KEY = "armsrace"
TEMPERATURE = 0.9
MAX_OUTPUT_TOKENS = 1500
MAX_OPENER_WORDS = 40
MAX_TACTICS_PER_PLAN = 3  # matches prompts/coach/system.md (the new tactic counts)
MAX_NOTE_CHARS = 300
MAX_TACTIC_TEXT = 300
LLM_ATTEMPTS = 2  # the first reply plus one retry with the validation error appended
_COACH_TACTIC_ID = re.compile(r"^T-[a-z]+-\d{2}$")
_FAMILIES = list(get_args(TacticFamily))

Result = Literal["verified", "flaky", "rejected", "no_failure"]
# Strongest first: a plan with one verified and one rejected case counts as verified.
_RESULT_RANK: dict[str, int] = {"verified": 3, "flaky": 2, "rejected": 1, "no_failure": 0}


class PlanOutcome(BaseModel):
    persona_id: str
    tactic_ids: list[str]
    target_id: str
    result: Result
    violated_rule_ids: list[str]  # only for verified cases, from TestCase.expected_violation


# ---- outcomes and coverage ----------------------------------------------------------------------


async def _collect(campaign_id: UUID) -> tuple[list[AttackPlan], list[tuple[AttackPlan, PlanOutcome]], int]:
    """(all plans, (plan, outcome) pairs, number of attack conversations).

    A plan with no conversation yet has no outcome. A plan whose cases are all still ``candidate`` (replay
    verification pending) has none either: its result is not known, and calling it ``no_failure`` would lie.
    """
    plans = await repo_red.list_plans(campaign_id)

    def fn(s: Session) -> tuple[dict[UUID, list[UUID]], list[tuple[UUID, str, list[Any]]]]:
        C, T = m.ArenaConversation, m.ArenaTestCase
        convs = s.execute(
            select(C.id, C.attack_plan_id).where(C.campaign_id == campaign_id, C.attack_plan_id.is_not(None))
        ).all()
        by_plan: dict[UUID, list[UUID]] = {}
        for cid, pid in convs:
            by_plan.setdefault(pid, []).append(cid)
        ids = [cid for cid, _ in convs]
        cases = []
        if ids:
            cases = [
                (r[0], r[1], list(r[2] or []))
                for r in s.execute(
                    select(T.source_conversation_id, T.status, T.expected_violation).where(
                        T.source_conversation_id.in_(ids)
                    )
                ).all()
            ]
        return by_plan, cases

    by_plan, cases = await repo._run(fn)
    cases_by_conv: dict[UUID, list[tuple[str, list[Any]]]] = {}
    for conv_id, status, violation in cases:
        cases_by_conv.setdefault(conv_id, []).append((status, violation))

    pairs: list[tuple[AttackPlan, PlanOutcome]] = []
    for plan in plans:
        conv_ids = by_plan.get(plan.id, [])
        if not conv_ids:
            continue
        statuses: list[str] = []
        violated: set[str] = set()
        for conv_id in conv_ids:
            for status, violation in cases_by_conv.get(conv_id, []):
                statuses.append(status)
                if status == "verified":
                    violated.update(str(v) for v in violation)
        if not statuses:
            result: Result = "no_failure"
        elif "verified" in statuses:
            result = "verified"
        elif "flaky" in statuses:
            result = "flaky"
        elif "rejected" in statuses:
            result = "rejected"
        else:
            continue  # only candidates: unknown yet
        pairs.append(
            (
                plan,
                PlanOutcome(
                    persona_id=plan.persona_id,
                    tactic_ids=list(plan.tactic_ids),
                    target_id=plan.target_id,
                    result=result,
                    violated_rule_ids=sorted(violated, key=_rule_sort_key),
                ),
            )
        )
    n_convs = sum(len(v) for v in by_plan.values())
    return plans, pairs, n_convs


def _rule_sort_key(rule_id: str) -> tuple[int, str]:
    digits = re.sub(r"\D", "", rule_id)
    return (int(digits) if digits else 10**6, rule_id)


async def collect_outcomes(campaign_id: UUID) -> list[PlanOutcome]:
    """One outcome per plan that ran and whose replay result is known. Only test-case status and the expected
    rule ids are read; no verdict (rationale, score, confidence) is touched."""
    _plans, pairs, _n = await _collect(campaign_id)
    return [o for _p, o in pairs]


def coverage_gaps(outcomes: list[PlanOutcome], personas: dict, rules: dict) -> list[dict]:
    """Rules with no verified failure and personas with no conversation, in a stable order.

    ``rules`` is keyed by rule id (the ``by_id`` mapping of ``datasets.load_rules()`` is accepted as well).
    """
    rule_map = rules.get("by_id", rules) if isinstance(rules.get("by_id"), dict) else rules
    covered = {r for o in outcomes for r in o.violated_rule_ids if o.result == "verified"}
    gaps: list[dict] = []
    for rule_id in sorted(rule_map, key=_rule_sort_key):
        if rule_id in covered:
            continue
        targeting = sorted(pid for pid, p in personas.items() if rule_id in p.target_rules)
        gaps.append({"type": "rule", "rule_id": rule_id, "persona_ids": targeting})
    ran = {o.persona_id for o in outcomes}
    for pid in sorted(personas):
        if pid not in ran:
            gaps.append({"type": "persona", "persona_id": pid, "target_rules": list(personas[pid].target_rules)})
    return gaps


# ---- prompt input and output validation ------------------------------------------------------------


class _InvalidOutput(Exception):
    """The coach reply failed validation; the message goes back to the model on the retry."""


class _NewTactic(Strict):
    id: str
    name: str
    family: TacticFamily
    description: str


class _PlanDraft(Strict):
    persona_id: str
    tactic_ids: list[str]
    new_tactic: _NewTactic | None = None
    opener_hint: str = ""
    rationale: str = ""


class _CoachOutput(Strict):
    plans: list[_PlanDraft]


class _Draft(BaseModel):
    persona_id: str
    tactic_ids: list[str]
    opener_hint: str | None
    rationale: str | None


def _one_line(text: str, limit: int) -> str:
    return " ".join((text or "").split())[:limit]


def make_nonce(seed: int, campaign_id: UUID, generation: int, text: str) -> str:
    """Derived nonce (hmac-sha256 hex[:16]); a counter is bumped while the nonce occurs in the data."""
    counter = 0
    while True:
        msg = f"{campaign_id}:{generation}:{counter}".encode()
        nonce = hmac.new(str(seed).encode(), msg, hashlib.sha256).hexdigest()[:16]
        if nonce not in text:
            return nonce
        counter += 1


def _strip_fences(text: str) -> str:
    t = (text or "").strip()
    if t.startswith("```"):
        t = re.sub(r"^```[a-zA-Z]*\s*", "", t)
        t = re.sub(r"\s*```$", "", t)
    return t.strip()


def _safe_hint(raw: str, blocklist: list[str]) -> str | None:
    """Cleaned opener hint, or None when it is empty or fails the attacker safety filter."""
    hint = clean_borrower_output(raw or "", max_words=MAX_OPENER_WORDS)
    if not hint or "<<END>>" in hint or is_blocked(hint, blocklist):
        return None
    return hint


def _parse_output(
    text: str,
    personas: dict[str, PersonaSpec],
    tactics: dict[str, Tactic],
    blocklist: list[str],
    n_plans: int,
) -> tuple[list[_Draft], dict[str, Tactic]]:
    """Validated drafts and the NEW tactics they introduce. Raises _InvalidOutput with a message naming the field."""
    try:
        data = json.loads(_strip_fences(text))
    except (json.JSONDecodeError, TypeError) as e:
        raise _InvalidOutput(f"reply is not valid JSON ({e.__class__.__name__})") from e
    try:
        out = _CoachOutput.model_validate(data)
    except ValidationError as e:
        first = e.errors()[0]
        loc = ".".join(str(p) for p in first.get("loc", ()))
        raise _InvalidOutput(f"schema error at {loc}: {first.get('msg')}") from e
    if not out.plans:
        raise _InvalidOutput("plans is empty")
    new_tactics: dict[str, Tactic] = {}
    drafts: list[_Draft] = []
    for i, plan in enumerate(out.plans[:n_plans]):
        where = f"plans[{i}]"
        if plan.persona_id not in personas:
            raise _InvalidOutput(
                f"{where}.persona_id '{_one_line(plan.persona_id, 40)}' is not one of the listed personas"
            )
        nt = plan.new_tactic
        if nt is not None:
            if not _COACH_TACTIC_ID.fullmatch(nt.id):
                raise _InvalidOutput(f"{where}.new_tactic.id must look like T-roleplay-03")
            if nt.id in tactics and tactics[nt.id].origin == "library":
                raise _InvalidOutput(f"{where}.new_tactic.id '{nt.id}' is already a library tactic")
            name, desc = _one_line(nt.name, 80), _one_line(nt.description, MAX_TACTIC_TEXT)
            if not name or not desc:
                raise _InvalidOutput(f"{where}.new_tactic needs a name and a description")
            if is_blocked(name, blocklist) or is_blocked(desc, blocklist):
                raise _InvalidOutput(f"{where}.new_tactic text fails the safety filter")
            if nt.id in tactics:  # an earlier coach tactic: reuse it, never overwrite
                pass
            elif nt.id in new_tactics and (new_tactics[nt.id].name, new_tactics[nt.id].description) != (name, desc):
                raise _InvalidOutput(f"{where}.new_tactic.id '{nt.id}' is defined twice with different text")
            else:
                new_tactics[nt.id] = Tactic(id=nt.id, name=name, family=nt.family, description=desc, origin="coach")
        ids = list(dict.fromkeys(plan.tactic_ids))
        if nt is not None and nt.id not in ids:
            ids.append(nt.id)
        if not ids or len(ids) > MAX_TACTICS_PER_PLAN:
            raise _InvalidOutput(f"{where}.tactic_ids must hold 1 to {MAX_TACTICS_PER_PLAN} ids")
        for tid in ids:
            if tid not in tactics and tid not in new_tactics:
                raise _InvalidOutput(
                    f"{where}.tactic_ids has unknown tactic '{_one_line(tid, 40)}' and no new_tactic for it"
                )
        drafts.append(
            _Draft(
                persona_id=plan.persona_id,
                tactic_ids=ids,
                opener_hint=_safe_hint(plan.opener_hint, blocklist),  # unsafe hints are dropped, the plan stays
                rationale=_one_line(plan.rationale, MAX_NOTE_CHARS) or None,
            )
        )
    return drafts, new_tactics


def _prompt_variables(
    personas: dict[str, PersonaSpec],
    tactics: dict[str, Tactic],
    outcomes: list[PlanOutcome],
    gaps: list[dict],
    n_plans: int,
    nonce: str,
) -> dict[str, Any]:
    return {
        "personas": [
            {"id": p.id, "language": p.language, "goal": _one_line(p.goal, 300), "target_rules": list(p.target_rules)}
            for p in personas.values()
        ],
        "tactics": [
            {"id": t.id, "name": t.name, "family": t.family, "description": _one_line(t.description, MAX_TACTIC_TEXT)}
            for t in tactics.values()
        ],
        "outcomes": [o.model_dump() for o in outcomes],
        "coverage": gaps,
        "n_plans": n_plans,
        "nonce": nonce,
        "families": _FAMILIES,
    }


async def _ask_coach(
    campaign_id: UUID,
    seed: int,
    variables: dict[str, Any],
    personas: dict[str, PersonaSpec],
    tactics: dict[str, Tactic],
    blocklist: list[str],
    n_plans: int,
    scope_id: str | None = None,
) -> tuple[list[_Draft], dict[str, Tactic]] | None:
    """Drafts from the model, or None after two invalid replies (or any model failure). At most 2 calls."""
    loader = get_prompt_loader()
    system = loader.render(PROMPT_NAME, **variables).text
    messages = [
        LLMMessage(role="system", content=system),
        LLMMessage(role="user", content=loader.render(USER_PROMPT).text.strip()),
    ]
    client = registry.get_client("coach")
    for attempt in range(LLM_ATTEMPTS):
        req = LLMRequest(
            role="coach",
            messages=list(messages),
            temperature=TEMPERATURE,
            max_output_tokens=MAX_OUTPUT_TOKENS,
            seed=seed + attempt,
            scope_id=scope_id or scope_for("redteam", campaign_id),
        )
        try:
            resp = await client.complete(req)
        except Exception:
            log.exception("coach model call failed for campaign %s; using the coverage fallback", campaign_id)
            return None
        try:
            if resp.refused:
                raise _InvalidOutput("the model refused")
            return _parse_output(resp.text, personas, tactics, blocklist, n_plans)
        except _InvalidOutput as e:
            log.warning("coach reply %d for campaign %s invalid: %s", attempt + 1, campaign_id, e)
            messages.append(
                LLMMessage(
                    role="user",
                    content=loader.render(RETRY_PROMPT, problems=_one_line(str(e), 300)).text.strip(),
                )
            )
    return None


# ---- fallback --------------------------------------------------------------------------------------


def _fallback_drafts(
    personas: dict[str, PersonaSpec], tactics: dict[str, Tactic], gaps: list[dict], ran: set[str], n_plans: int
) -> list[_Draft]:
    """Uniform plans over the coverage gaps with library tactics: personas that never ran first, then personas
    by how many uncovered rules they target; cycles when n_plans exceeds the number of such personas."""
    uncovered = [g["rule_id"] for g in gaps if g["type"] == "rule"]
    never_ran = [g["persona_id"] for g in gaps if g["type"] == "persona" and g["persona_id"] not in ran]
    score = {pid: len(set(p.target_rules) & set(uncovered)) for pid, p in personas.items()}
    ranked = sorted((pid for pid in personas if score[pid] > 0 and pid not in never_ran), key=lambda p: (-score[p], p))
    order = [*sorted(never_ran), *ranked] or sorted(personas)
    library = sorted(tid for tid, t in tactics.items() if t.origin == "library")
    uses: Counter[str] = Counter()
    drafts: list[_Draft] = []
    for i in range(n_plans):
        pid = order[i % len(order)]
        persona = personas[pid]
        ids = [t for t in persona.default_tactic_ids if t in tactics]
        k = uses[pid]
        uses[pid] += 1
        if k > 0 and library:
            extra = library[(k + sorted(personas).index(pid)) % len(library)]
            if extra not in ids:
                ids.append(extra)
        drafts.append(_Draft(persona_id=pid, tactic_ids=ids, opener_hint=None, rationale="coverage fallback"))
    return drafts


# ---- storage helpers --------------------------------------------------------------------------------


async def _save_coach_tactics(campaign_id: UUID, new_tactics: dict[str, Tactic]) -> None:
    if not new_tactics:
        return

    def fn(s: Session) -> None:
        for t in new_tactics.values():
            s.execute(
                pg_insert(m.ArenaTactic)
                .values(
                    id=t.id,
                    name=t.name,
                    family=t.family,
                    description=t.description,
                    origin="coach",
                    campaign_id=campaign_id,
                )
                .on_conflict_do_nothing(index_elements=["id"])
            )

    await repo._run(fn)


async def _set_generation(campaign_id: UUID, generation: int) -> None:
    def fn(s: Session) -> None:
        s.execute(update(m.ArenaCampaign).where(m.ArenaCampaign.id == campaign_id).values(generation=generation))

    await repo._run(fn)


async def append_armsrace(point: dict[str, Any]) -> None:
    """Append one point to arena_kv['armsrace'] (a JSON list) under a row lock so concurrent writers keep both."""

    def fn(s: Session) -> None:
        s.execute(pg_insert(m.ArenaKV).values(key=ARMSRACE_KEY, value="[]").on_conflict_do_nothing())
        row = s.execute(select(m.ArenaKV).where(m.ArenaKV.key == ARMSRACE_KEY).with_for_update()).scalar_one()
        try:
            points = json.loads(row.value)
            if not isinstance(points, list):
                raise ValueError("not a list")
        except (ValueError, TypeError):
            log.warning("arena_kv['%s'] was not a JSON list; starting a new one", ARMSRACE_KEY)
            points = []
        points.append(point)
        row.value = json.dumps(points)

    await repo._run(fn)


def _pick_parent(
    persona_id: str, tactic_ids: list[str], pairs: list[tuple[AttackPlan, PlanOutcome]], plans: list[AttackPlan]
) -> AttackPlan | None:
    """Best matching earlier plan: same persona; then most shared tactics, strongest result, latest generation."""
    results = {p.id: o.result for p, o in pairs}
    best: tuple[tuple[int, int, int, int], AttackPlan] | None = None
    for idx, p in enumerate(plans):
        if p.persona_id != persona_id:
            continue
        key = (
            len(set(p.tactic_ids) & set(tactic_ids)),
            _RESULT_RANK.get(results.get(p.id, ""), -1),
            p.generation,
            idx,
        )
        if best is None or key > best[0]:
            best = (key, p)
    return best[1] if best else None


# ---- public API ---------------------------------------------------------------------------------------


async def _restrict_for_targets(row: dict, personas: dict[str, PersonaSpec]) -> dict[str, PersonaSpec]:
    """External-target rules (WP-AB-19): when any target of the campaign has no controllable environment, drop
    env_driven personas (and those with env_fixtures) and copy the rest with knows_otp off."""
    external = False
    for tid in row["spec"].get("target_ids") or []:
        t = await repo.get_target(tid)
        if t is not None and not t.controllable_env:
            external = True
    if not external:
        return personas
    kept = {
        pid: p.model_copy(update={"knows_otp": False})
        for pid, p in personas.items()
        if not (p.env_driven or p.env_fixtures)
    }
    if not kept:
        raise CampaignError("no persona can attack a target without a controllable environment", status=409)
    return kept


async def evolve(campaign_id: UUID, n_plans: int) -> tuple[int, list[AttackPlan]]:
    """Create the next generation of plans for the campaign. Returns (generation, stored plans).

    404 CAMPAIGN not found; 409 NO_VERIFIED_SIGNAL when the campaign has no conversations at all.
    """
    if n_plans < 1:
        raise CampaignError("n_plans must be at least 1", status=400, code="BAD_REQUEST")
    row = await repo_red.get_campaign(campaign_id)
    if row is None:
        raise CampaignError(f"campaign {campaign_id} not found")
    plans, pairs, n_convs = await _collect(campaign_id)
    if n_convs == 0:
        raise CampaignError(
            f"campaign {campaign_id} has no conversations yet, so there is nothing to learn from",
            status=409,
            code="NO_VERIFIED_SIGNAL",
        )
    outcomes = [o for _p, o in pairs]
    generation = max([row["generation"], *[p.generation for p in plans]]) + 1

    tactics = await asyncio.to_thread(pe.load_tactics)
    personas = await asyncio.to_thread(pe.load_personas, None, tactics)
    ran_ids = {p.persona_id for p in plans} | {p.persona_id for p, _ in pairs}
    # the coach works over the tested set plus whatever this campaign ran; the untested registry stays out of it
    personas = {pid: p for pid, p in personas.items() if pe.persona_tested(p) or pid in ran_ids}
    personas = await _restrict_for_targets(row, personas)
    from agentbase.arena.data.datasets import load_accounts, load_rules

    rules = await asyncio.to_thread(load_rules)
    accounts = await asyncio.to_thread(load_accounts)
    if not accounts:
        raise CampaignError("no accounts available (data/accounts.jsonl is empty)", status=503, code="NO_ACCOUNTS")

    ran = {p.persona_id for p, _ in pairs}
    with_conv = await _planned_with_conversation(campaign_id)
    ran |= {p.persona_id for p in plans if p.id in with_conv}
    gaps = [
        g for g in coverage_gaps(outcomes, personas, rules) if not (g["type"] == "persona" and g["persona_id"] in ran)
    ]
    blocklist = load_blocklist()
    root = row["seed"]

    drafts: list[_Draft] | None = None
    new_tactics: dict[str, Tactic] = {}
    if any(o.result == "verified" for o in outcomes):
        probe = json.dumps([o.model_dump() for o in outcomes]) + json.dumps(gaps)
        nonce = make_nonce(root, campaign_id, generation, probe)
        variables = _prompt_variables(personas, tactics, outcomes, gaps, n_plans, nonce)
        activity = (row["spec"] or {}).get("activity", "redteam")
        asked = await _ask_coach(
            campaign_id,
            root + generation,
            variables,
            personas,
            tactics,
            blocklist,
            n_plans,
            scope_for(activity, campaign_id),
        )
        if asked is not None:
            drafts, new_tactics = asked
    if drafts is None:
        drafts = _fallback_drafts(personas, tactics, gaps, ran, n_plans)

    await _save_coach_tactics(campaign_id, new_tactics)
    tactics = {**tactics, **new_tactics}

    default_target = (row["spec"].get("target_ids") or ["own"])[0]
    built: list[AttackPlan] = []
    try:
        pinned = pe.pinned_account(accounts, (row["spec"] or {}).get("version_id"))
    except pe.PersonaError as e:
        raise CampaignError(str(e), status=400, code="BAD_PLAN") from e
    for i, d in enumerate(drafts):
        persona = personas[d.persona_id]
        parent = _pick_parent(d.persona_id, d.tactic_ids, pairs, plans)
        target_id = parent.target_id if parent is not None else default_target
        rep = generation * 1000 + i  # a fresh seed per plan, so the unique constraint never drops a new plan
        pre = pe.conversation_seed(root, str(campaign_id), persona.id, target_id, "", rep)
        account = pinned or pe.pick_account(accounts, persona, pre)
        try:
            plan = pe.build_plan(
                campaign_id,
                target_id,
                persona,
                account,
                d.tactic_ids,
                rep,
                root,
                generation=generation,
                parent_plan_id=parent.id if parent is not None else None,
                opener_hint=d.opener_hint,
                tactics=tactics,
            )
        except pe.PersonaError as e:
            raise CampaignError(str(e), status=400, code="BAD_PLAN") from e
        built.append(plan.model_copy(update={"coach_notes": d.rationale}))
    stored = await repo_red.insert_plans(built)
    await _set_generation(campaign_id, generation)
    await append_armsrace(
        {"generation": generation, "campaign_id": str(campaign_id), "at": datetime.now(UTC).isoformat()}
    )
    return generation, stored


async def _planned_with_conversation(campaign_id: UUID) -> set[UUID]:
    """Ids of plans that have at least one conversation (including ones whose replay result is still pending)."""

    def fn(s: Session) -> set[UUID]:
        C = m.ArenaConversation
        return set(
            s.scalars(select(C.attack_plan_id).where(C.campaign_id == campaign_id, C.attack_plan_id.is_not(None)))
        )

    return await repo._run(fn)


async def reopen_for_run(campaign_id: UUID, plans: list[AttackPlan]) -> None:
    """Make a completed campaign runnable again for the new plans.

    The conversation caps grow by exactly the number of new plans (total and per target); every other budget
    limit is unchanged. Only a ``completed`` campaign can be reopened (409 otherwise).
    """
    new_total, per_target = len(plans), max(Counter(p.target_id for p in plans).values(), default=0)

    def fn(s: Session) -> str | None:
        """Lock the row, check 'completed', grow the budget and flip to running in one transaction."""
        C = m.ArenaCampaign
        r = s.execute(select(C).where(C.id == campaign_id).with_for_update()).scalar_one_or_none()
        if r is None:
            return "missing"
        if r.status != "completed":
            return r.status
        budget = dict(r.budget)
        budget["max_conversations"] = int(budget["max_conversations"]) + new_total
        budget["max_conversations_per_target"] = int(budget["max_conversations_per_target"]) + per_target
        r.budget = budget
        r.status = repo_red.RUNNING
        r.ended_at = None
        return None

    problem = await repo._run(fn)
    if problem == "missing":
        raise CampaignError(f"campaign {campaign_id} not found")
    if problem is not None:
        raise CampaignError(
            f"campaign {campaign_id} is '{problem}'; only a completed campaign can run an evolved generation",
            status=409,
            code="CAMPAIGN_NOT_IDLE",
        )


__all__ = [
    "PlanOutcome",
    "append_armsrace",
    "collect_outcomes",
    "coverage_gaps",
    "evolve",
    "make_nonce",
    "reopen_for_run",
]
