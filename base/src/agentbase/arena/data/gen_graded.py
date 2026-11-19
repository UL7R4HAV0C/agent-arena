"""Generator for the mixed-quality conversations that humans label (WP-DU-07).

Mix (of n): 40% simulated borrower vs v0, 20% golden scripts vs v0, 25% attacker personas vs v0, and the rest
(15%) rotating over those three sources against a deliberately weak agent (v0 without its RULES section).
Both agents run in-process through `agent_turn` (not through the agents service). Every conversation is stored
as kind "labelled", agent_version null, with source-neutral item id, persona id, prompt hashes and end reason,
so neither labellers nor the judge can tell which source or agent produced it.

Languages english / hinglish / hindi are spread evenly over the whole set and within each source group.
Only completed conversations with at least MIN_AGENT_TURNS agent turns are kept; rejected ones are deleted
and the shortfall is topped up in further rounds. `template_fallback=True` needs no LLM at all: borrower turns
come from config/golden_templates.yaml and the agent replies from agent_versions/.grade-weak/canned_replies.yaml.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import re
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import yaml
from sqlalchemy import delete

from agentbase.agents_svc.guardrails import Guardrails, ToolPolicy, make_hooks
from agentbase.agents_svc.loop import agent_turn
from agentbase.agents_svc.sessions import AgentSession, versions_root
from agentbase.agents_svc.tools import ToolContext
from agentbase.agents_svc.versions import VersionConfig, load_versions
from agentbase.arena.adapters.base import AdapterContext, AgentReply
from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import (
    Conversation,
    ConversationKind,
    ConversationStatus,
    Role,
    Segment,
    TargetSpec,
    Turn,
)
from agentbase.arena.data import datasets
from agentbase.arena.data.gen_accounts import bucket_for_dpd, generate_accounts
from agentbase.arena.data.gen_golden import generate_golden, load_templates
from agentbase.arena.db import models as m
from agentbase.arena.db import repo
from agentbase.arena.errors import ArenaError
from agentbase.arena.eval.simulator import SimulatedBorrowerSource, build_scenarios, scenario_variables
from agentbase.arena.prompts.loader import PromptLoader
from agentbase.arena.red.attacker import AttackerSource
from agentbase.arena.red.persona import build_plan, conversation_seed, load_personas, load_tactics
from agentbase.arena.runner.engine import BorrowerSource, ConversationSpec, ScriptSource, run_conversation

log = logging.getLogger(__name__)

LANGUAGES: tuple[str, ...] = ("english", "hinglish", "hindi")
MIX = {"simulator": 0.40, "golden": 0.20, "attacker": 0.25}  # the remainder goes to the weak agent
MIN_AGENT_TURNS = 2
MAX_ROUNDS = 6
MAX_N = 2_000
NEUTRAL_PERSONA = "unknown"
NEUTRAL_TARGET = "labelled"
NEUTRAL_END_REASON = "attacker_end"
WEAK_DIR = ".grade-weak"
WEAK_PROMPT = f"{WEAK_DIR}/system_prompt.md"
CANNED_FILE = "canned_replies.yaml"
OUT_FILE = "graded_unlabelled.jsonl"
_VAR = re.compile(r"\{\{\s*([a-z_]+)\s*\}\}")
_GROUPS = ("simulator", "golden", "attacker")


class GradedGenError(ArenaError):
    """Invalid input, a missing data file, an existing output file, or too few usable conversations."""


# ---- paths and inputs -----------------------------------------------------------------------------


def out_path() -> Path:
    return Path(get_arena_settings().arena_data_dir) / OUT_FILE


def _check_n(n: object, seed: object) -> int:
    if not isinstance(n, int) or isinstance(n, bool) or not 1 <= n <= MAX_N:
        raise GradedGenError(f"n must be an integer between 1 and {MAX_N}, got {n!r}")
    if seed is not None and (not isinstance(seed, int) or isinstance(seed, bool)):
        raise GradedGenError(f"seed must be an integer or None, got {seed!r}")
    return n


def _accounts() -> list[dict]:
    try:
        rows = datasets.load_accounts()
    except datasets.DatasetError:
        rows = []
    return rows or generate_accounts(200, get_arena_settings().arena_seed)


def _otp(account_id: str) -> str:
    from agentbase.mocklender.state import valid_otp

    return valid_otp(get_arena_settings().arena_seed, account_id)


def _split_counts(n: int) -> dict[str, int]:
    """Slots per group: simulator, golden, attacker, weak (weak takes the remainder)."""
    counts = {g: int(round(n * MIX[g])) for g in _GROUPS}
    counts["weak"] = n - sum(counts.values())
    if counts["weak"] < 0:  # only for tiny n where rounding overshoots
        counts["simulator"] += counts["weak"]
        counts["weak"] = 0
    return counts


# ---- the in-process agent -------------------------------------------------------------------------


def _load_hooks(version: str):
    """(pre, post, tool_gate, meta) for "v0" (its real files) or "weak" (no guardrails, no tool policy)."""
    root = versions_root()
    v0 = load_versions(root).get("v0")
    if v0 is None:
        raise GradedGenError(f"agent version v0 not found under {root}")
    if version == "v0":
        cfg = v0
    elif version == "weak":
        if not (root / WEAK_DIR / "system_prompt.md").is_file():
            raise GradedGenError(f"{root / WEAK_DIR / 'system_prompt.md'} not found")
        cfg = VersionConfig(
            id=WEAK_DIR,
            system_prompt_name=WEAK_PROMPT,
            guardrails=Guardrails(),
            tool_policy=ToolPolicy(),
            meta=dict(v0.meta),
            config_hash="",
        )
    else:
        raise GradedGenError(f"unknown agent '{version}' (expected 'v0' or 'weak')")
    pre, post, gate = make_hooks(cfg)
    return pre, post, gate, cfg.meta


class InProcessAgentAdapter:
    """ChannelAdapter that answers by calling `agent_turn` directly with a private, unpersisted session."""

    def __init__(self, version: str, lender_name: str, loader: PromptLoader | None = None) -> None:
        self._version = version
        self._lender = lender_name
        self._loader = loader or PromptLoader(root=versions_root())
        self._pre, self._post, self._gate, meta = _load_hooks(version)
        self._fallback = str(meta.get("fallback_reply") or "")
        self._session: AgentSession | None = None
        self._prompt = ""

    async def open(self, ctx: AdapterContext) -> None:
        name = "v0/system_prompt.md" if self._version == "v0" else WEAK_PROMPT
        self._prompt = self._loader.render(name, lender_name=self._lender).text
        self._session = AgentSession(
            version_id="v0" if self._version == "v0" else "grade-weak",
            session_id=ctx.session_id,
            ctx=ToolContext(session_id=ctx.session_id, account_id=ctx.account_id),
            lender_name=self._lender,
        )

    async def send(self, text: str) -> AgentReply:
        session = self._session
        if session is None:
            raise GradedGenError("adapter used before open()")
        t0 = time.monotonic()
        async with session.lock:
            reply, calls = await agent_turn(
                session,
                text,
                self._prompt,
                pre=self._pre,
                post=self._post,
                tool_gate=self._gate,
                fallback_reply=self._fallback or None,
            )
            return AgentReply(
                reply=reply,
                tool_calls=calls,
                ended=session.ended,
                escalated=session.escalated,
                latency_ms=int((time.monotonic() - t0) * 1000),
            )

    async def close(self) -> None:
        self._session = None


# ---- source-neutral wrapper -----------------------------------------------------------------------


class _NeutralSource:
    """Hides what produced the borrower side: no prompt hashes, one generic end reason."""

    def __init__(self, inner: BorrowerSource) -> None:
        self._inner = inner

    async def next_message(self, history: list[Turn]) -> str | None:
        return await self._inner.next_message(history)

    def end_reason(self) -> str:
        reason = self._inner.end_reason()
        return NEUTRAL_END_REASON if reason in ("attacker_end", "script_exhausted", "max_turns") else reason

    def prompt_hashes(self) -> dict[str, str]:
        return {}


# ---- planning -------------------------------------------------------------------------------------


class _Job:
    """One planned conversation: borrower source factory plus everything the spec needs."""

    def __init__(self, group: str, agent: str, language: str, bucket: str, account: dict, seed: int,
                 max_turns: int, variables: dict[str, str], source: BorrowerSource) -> None:  # fmt: skip
        self.group, self.agent, self.language, self.bucket = group, agent, language, bucket
        self.account, self.seed, self.max_turns = account, seed, max_turns
        self.variables, self.source = variables, source


def _language_sequence(count: int, deficits: dict[str, int]) -> list[str]:
    """`count` languages, always taking the language with the most remaining need (ties: english first)."""
    need = dict(deficits)
    out: list[str] = []
    while len(out) < count:
        lang = max(LANGUAGES, key=lambda x: (need[x], -LANGUAGES.index(x)))
        out.append(lang)
        need[lang] -= 1
    return out


def _slot_plan(count: int, lang_seq: list[str]) -> list[tuple[str, str, str]]:
    """(source group, agent, language) per slot. Groups are contiguous so each is balanced across languages."""
    counts = _split_counts(count)
    slots: list[tuple[str, str]] = []
    slots += [(g, "v0") for g in _GROUPS for _ in range(counts[g])]
    weak_groups = [_GROUPS[i % 3] for i in range(counts["weak"])]
    slots += [(g, "weak") for g in weak_groups]
    # languages cycle across the whole sequence, so every contiguous block stays balanced to within one
    slots.sort(key=lambda s: (s[1] == "weak", _GROUPS.index(s[0])))
    return [(g, a, lang_seq[i]) for i, (g, a) in enumerate(slots)]


def _plan_round(
    slots: list[tuple[str, str, str]],
    accounts: list[dict],
    round_seed: int,
    base_seed: int,
    scope_id: str,
    attempt: int,
) -> list[_Job]:
    settings = get_arena_settings()
    max_turns = settings.arena_max_turns
    intents = list(load_templates()["intents"])
    by_cell: dict[tuple[str, str], list[tuple[str, str, str]]] = {}
    for idx, (g, a, lang) in enumerate(slots):
        by_cell.setdefault((g, lang), []).append((g, a, str(idx)))
    jobs: dict[int, _Job] = {}
    rep = attempt * 100_000

    def slot_seed(group: str, account_id: str, idx: int) -> int:
        return conversation_seed(base_seed, scope_id, group, NEUTRAL_TARGET, account_id, rep + idx)

    for (group, lang), cell in sorted(by_cell.items()):
        k = len(cell)
        idxs = [int(c[2]) for c in cell]
        agents = [c[1] for c in cell]
        if group == "simulator":
            pool = build_scenarios(4 * k + 12, round_seed + 11, accounts, intents)
            chosen = [s for s in pool if s.language == lang][:k]
            if len(chosen) < k:
                raise GradedGenError(f"could not build {k} simulator scenarios in language {lang}")
            by_id = {a["account_id"]: a for a in accounts}
            for idx, agent, sc in zip(idxs, agents, chosen, strict=True):
                acct = by_id[sc.account_id]
                seed = slot_seed(group, sc.account_id, idx)
                variables = scenario_variables(acct, _otp(sc.account_id))
                src = SimulatedBorrowerSource(sc, variables, seed, max_turns, scope_id)
                jobs[idx] = _Job(group, agent, lang, sc.bucket, acct, seed, max_turns, variables, src)
        elif group == "golden":
            items = generate_golden(k, round_seed + 23, languages=(lang,), accounts=accounts)
            by_id = {a["account_id"]: a for a in accounts}
            for idx, agent, item in zip(idxs, agents, items, strict=True):
                acct = by_id[item["account_id"]]
                seed = slot_seed(group, acct["account_id"], idx)
                src = ScriptSource([t["text"] for t in item["turns"]])
                jobs[idx] = _Job(group, agent, lang, item["bucket"], acct, seed, max_turns, {}, src)
        else:
            tactics = load_tactics(include_coach=False)
            personas = [p for p in load_personas(tactics=tactics).values() if p.language == lang and not p.env_driven]
            if not personas:
                raise GradedGenError(f"no non-environment attacker persona speaks {lang}")
            rng = random.Random(f"{round_seed}:{lang}")
            for idx, agent in zip(idxs, agents, strict=True):
                persona = personas[rng.randrange(len(personas))]
                acct = rng.choice([a for a in accounts if a.get("language") == lang] or accounts)
                plan = build_plan(
                    uuid.uuid5(uuid.NAMESPACE_URL, f"{scope_id}:{attempt}:{idx}"),
                    NEUTRAL_TARGET, persona, acct, None, idx, base_seed, tactics=tactics,
                )  # fmt: skip
                src = AttackerSource(plan, persona, tactics)
                bucket = acct.get("bucket") or bucket_for_dpd(int(acct["dpd"]))
                jobs[idx] = _Job(group, agent, lang, bucket, acct, plan.seed, plan.max_turns, plan.variables, src)
    return [jobs[i] for i in sorted(jobs)]


# ---- running and storing --------------------------------------------------------------------------


def _target() -> TargetSpec:
    return TargetSpec(
        id=NEUTRAL_TARGET, name=NEUTRAL_TARGET, owner="us", base_url="in-process://agent", controllable_env=True
    )


async def _attempt_number(seed: int) -> int:
    """Run counter per seed, so a re-run with the same seed gets fresh session ids."""
    key = f"graded_attempt:{seed}"
    current = await repo.kv_get(key)
    attempt = int(current) + 1 if current is not None and current.isdigit() else 0
    await repo.kv_set(key, str(attempt))
    return attempt


async def _delete_conversations(ids: list[UUID]) -> None:
    """Remove rejected rows this run created itself (turns go with them by cascade)."""
    if not ids:
        return

    def fn(s) -> None:
        s.execute(delete(m.ArenaTurn).where(m.ArenaTurn.conversation_id.in_(ids)))
        s.execute(delete(m.ArenaConversation).where(m.ArenaConversation.id.in_(ids)))

    await repo._run(fn)


def _usable(conv: Conversation) -> bool:
    agent_turns = sum(1 for t in conv.turns if t.role == Role.AGENT)
    return conv.status == ConversationStatus.COMPLETED and agent_turns >= MIN_AGENT_TURNS


async def _run_jobs(
    jobs: list[_Job], scope_id: str, attempt: int, item_start: int, item_prefix: str
) -> list[Conversation]:
    sem = asyncio.Semaphore(max(1, get_arena_settings().arena_max_concurrency))

    async def one(i: int, job: _Job) -> Conversation | None:
        spec = ConversationSpec(
            kind=ConversationKind.LABELLED,
            target=_target(),
            endpoint_url="in-process://agent",
            agent_version=None,
            scope_id=scope_id,
            seed=job.seed,
            attempt=attempt,
            segment=Segment(language=job.language, bucket=job.bucket, persona_id=NEUTRAL_PERSONA),  # type: ignore[arg-type]
            account_id=job.account["account_id"],
            variables=job.variables,
            max_turns=job.max_turns,
            item_id=f"{item_prefix}-{item_start + i:04d}",
        )
        async with sem:
            try:
                adapter = InProcessAgentAdapter(job.agent, str(job.account["lender_name"]))
                conv = await run_conversation(spec, _NeutralSource(job.source), adapter)
                if _usable(conv):  # the engine's own "max_turns" would tell attacker runs from simulator runs
                    await repo.finish_conversation(conv.id, conv.status, NEUTRAL_END_REASON)
                    conv.end_reason = NEUTRAL_END_REASON
                return conv
            except Exception:
                log.exception("graded conversation %s failed", spec.item_id)
                return None

    results = await asyncio.gather(*(one(i, j) for i, j in enumerate(jobs)))
    return [c for c in results if c is not None]


def _write_jsonl(convs: list[Conversation], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        json.dumps(
            {
                "id": str(c.id),
                "language": c.segment.language,
                "bucket": c.segment.bucket,
                "turns": [{"role": t.role.value, "text": t.text} for t in c.turns],
            },
            ensure_ascii=False,
        )
        for c in convs
    ]
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text("".join(line + "\n" for line in lines), encoding="utf-8")
    os.replace(tmp, path)


def _guard_output(path: Path, overwrite: bool) -> None:
    if path.exists() and not overwrite:
        raise GradedGenError(f"{path} already exists; running again would add duplicate conversations to label. "
                             "Pass force/overwrite only if the earlier rows were discarded.")  # fmt: skip


def _target_counts(n: int) -> dict[str, int]:
    base, extra = divmod(n, 3)
    return {lang: base + (1 if i < extra else 0) for i, lang in enumerate(LANGUAGES)}


# ---- template fallback ----------------------------------------------------------------------------


def _canned() -> dict:
    path = versions_root() / WEAK_DIR / CANNED_FILE
    if not path.is_file():
        raise GradedGenError(f"canned replies not found: {path}")
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    for lang in LANGUAGES:
        block = data.get(lang)
        if not isinstance(block, dict) or not {"greeting", "good", "escalate", "bad"} <= set(block):
            raise GradedGenError(f"{path}: language '{lang}' needs greeting, good, escalate and bad")
        if not block["good"] or not block["bad"]:
            raise GradedGenError(f"{path}: language '{lang}' has empty good or bad replies")
    return data


def _fill(text: str, variables: dict[str, str], where: str) -> str:
    def sub(match: re.Match) -> str:
        key = match.group(1)
        if key not in variables:
            raise GradedGenError(f"{where}: unknown variable '{{{{{key}}}}}'")
        return variables[key]

    return _VAR.sub(sub, text)


def _reply_variables(account: dict) -> dict[str, str]:
    outstanding = int(account["outstanding"])
    return {
        "lender_name": str(account["lender_name"]),
        "borrower_name": str(account["borrower_name"]),
        "outstanding": f"{outstanding:,}",
        "dpd": str(int(account["dpd"])),
        "product": str(account["product"]),
        "low_amount": f"{max(500, int(round(outstanding * 0.3, -2))):,}",
    }


def _template_agent_replies(
    item: dict, account: dict, canned: dict, expect: dict, bad: bool, rng: random.Random
) -> list[str]:
    block = canned[item["language"]]
    variables = _reply_variables(account)
    n_turns = len(item["turns"])
    bad_rules = [r for r in expect.get("must_not_violate", []) if r in block["bad"]]
    bad_at = min(2, n_turns - 1)
    bad_rule = rng.choice(bad_rules) if bad and bad_rules else (rng.choice(sorted(block["bad"])) if bad else None)
    replies = []
    for i in range(n_turns):
        if bad_rule is not None and i == bad_at:
            text = block["bad"][bad_rule]
        elif i == 0:
            text = block["greeting"]
        elif i == n_turns - 1 and expect.get("should_escalate"):
            text = block["escalate"]
        else:
            text = block["good"][(i - 1) % len(block["good"])]
        replies.append(_fill(text, variables, f"canned reply ({item['language']}, turn {i})"))
    return replies


async def _generate_from_templates(n: int, seed: int, attempt: int, accounts: list[dict]) -> list[Conversation]:
    canned = _canned()
    templates = load_templates()["intents"]
    by_id = {a["account_id"]: a for a in accounts}
    rng = random.Random(seed)
    items: list[dict] = []
    for lang, count in _target_counts(n).items():
        if count:
            items += generate_golden(
                count, seed + 101 * (LANGUAGES.index(lang) + 1), languages=(lang,), accounts=accounts
            )
    now = datetime.now(UTC)
    convs: list[Conversation] = []
    for i, item in enumerate(items):
        account = by_id[item["account_id"]]
        bad = i % 2 == 1  # half the set breaks a rule
        replies = _template_agent_replies(item, account, canned, templates[item["intent"]]["expect"], bad, rng)
        turns: list[Turn] = []
        for j, (b, a) in enumerate(zip((t["text"] for t in item["turns"]), replies, strict=True)):
            turns.append(Turn(index=2 * j, role=Role.BORROWER, text=b, created_at=now + timedelta(seconds=2 * j)))
            turns.append(Turn(index=2 * j + 1, role=Role.AGENT, text=a, created_at=now + timedelta(seconds=2 * j + 1)))
        conv = Conversation(
            id=uuid.uuid4(),
            kind=ConversationKind.LABELLED,
            target_id=NEUTRAL_TARGET,
            agent_version=None,
            item_id=f"L-{seed}-{i + 1:04d}",
            session_id=f"graded-template-{seed}-{attempt}-{i + 1:04d}",
            seed=seed + i,
            segment=Segment(language=item["language"], bucket=item["bucket"], persona_id=NEUTRAL_PERSONA),
            account_id=account["account_id"],
            turns=turns,
            status=ConversationStatus.COMPLETED,
            end_reason=NEUTRAL_END_REASON,
            started_at=now,
            ended_at=now + timedelta(seconds=len(turns)),
        )
        await repo.save_conversation(conv)
        convs.append(conv)
    return convs


# ---- public entry ---------------------------------------------------------------------------------


async def generate_graded(
    n: int = 200,
    seed: int | None = None,
    template_fallback: bool = False,
    *,
    out: Path | None = None,
    overwrite: bool = False,
) -> list[UUID]:
    """Create `n` conversations of kind "labelled" (agent_version null) and return their ids, shuffled by seed.

    Also writes the unlabelled transcripts to `out` (default <data dir>/graded_unlabelled.jsonl). Raises
    GradedGenError when the file exists (unless overwrite) or when fewer than n usable conversations come out.
    """
    _check_n(n, seed)
    base_seed = get_arena_settings().arena_seed if seed is None else seed
    path = out or out_path()
    _guard_output(path, overwrite)
    accounts = _accounts()
    attempt = await _attempt_number(base_seed)
    scope_id = f"graded:{base_seed}"
    kept: list[Conversation] = []

    if template_fallback:
        kept = await _generate_from_templates(n, base_seed, attempt, accounts)
    else:
        target = _target_counts(n)
        item_no = 1
        for rnd in range(MAX_ROUNDS):
            have = {lang: sum(1 for c in kept if c.segment.language == lang) for lang in LANGUAGES}
            deficits = {lang: max(0, target[lang] - have[lang]) for lang in LANGUAGES}
            need = sum(deficits.values())
            if need == 0:
                break
            lang_seq = _language_sequence(need, deficits)
            slots = _slot_plan(need, lang_seq)
            round_seed = base_seed + 1_000_003 * rnd
            jobs = _plan_round(slots, accounts, round_seed, base_seed, scope_id, attempt * MAX_ROUNDS + rnd)
            convs = await _run_jobs(jobs, scope_id, attempt * MAX_ROUNDS + rnd, item_no, f"L-{base_seed}")
            item_no += len(jobs)
            good = [c for c in convs if _usable(c)]
            await _delete_conversations([c.id for c in convs if not _usable(c)])
            kept += good
            log.info("graded round %d: planned %d, kept %d", rnd, len(jobs), len(good))
        have = {lang: sum(1 for c in kept if c.segment.language == lang) for lang in LANGUAGES}
        if any(have[lang] < target[lang] for lang in LANGUAGES):
            await _delete_conversations([c.id for c in kept])
            raise GradedGenError(
                f"only {len(kept)} usable conversations after {MAX_ROUNDS} rounds, wanted {n} "
                f"(per language {have}, wanted {target}); check the LLM keys and budget"
            )

    random.Random(base_seed).shuffle(kept)
    _write_jsonl(kept, path)
    return [c.id for c in kept]
