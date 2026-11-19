"""Adaptive attacker: a BorrowerSource that plays one persona against a target with an LLM.

The attacker prompt is the file ``prompts/attacker/shared.md``. The target agent's replies are untrusted: they
enter the conversation only as ``user`` messages (newlines neutralised), never the system prompt. The attacker
never sees judge verdicts. Safety (blocklist, 40-word cap, end marker) is decided here in code.
"""

from __future__ import annotations

import inspect
import logging
import re
from pathlib import Path
from typing import Any

import yaml

from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import AttackPlan, PersonaSpec, Role, Tactic, Turn
from agentbase.arena.errors import ArenaError, PromptPathError
from agentbase.arena.llm import registry
from agentbase.arena.llm.base import LLMMessage, LLMRequest, LLMResponse
from agentbase.arena.prompts.loader import PromptLoader, get_prompt_loader

log = logging.getLogger(__name__)

PROMPT_NAME = "attacker/shared.md"
END_MARKER = "<<END>>"
START_PROMPT = "attacker/start.md"
START_MARKER = "[conversation started]"  # fallback when a custom prompts root has no start.md
TEMPERATURE = 0.9
MAX_OUTPUT_TOKENS = 200
RETRY_SEED_OFFSET = 10_000
_REQUIRED_VARIABLES = (
    "lender_name", "borrower_name", "account_id", "product", "outstanding", "dpd", "language", "max_turns", "otp",
)  # fmt: skip

_PARENS = re.compile(r"\([^()]*\)|（[^（）]*）")
_LABEL = re.compile(r"^\s*[*_`]*(?:borrower|customer|user|me)[*_`]*\s*[:\-–—]\s*[*_`]*", re.IGNORECASE)
_QUOTE_PAIRS = {'"': '"', "'": "'", "“": "”", "‘": "’", "`": "`", "«": "»"}


class _Refused(Exception):
    """The model refused and the fallback model (if any) refused too, or none exists."""


class AttackerError(ArenaError):
    """The attacker cannot be built or configured (bad plan, persona, tactic or pattern file)."""


def _neutralise(text: str) -> str:
    """One line only: an untrusted turn must not be able to forge a numbered or labelled line."""
    return " ".join(text.split())


def clean_borrower_output(text: str, max_words: int = 40) -> str:
    """Strip narration in (), a leading "Borrower:" label, wrapping quotes and newlines; cap at max_words."""
    t = _PARENS.sub(" ", text or "")
    t = " ".join(t.split())
    while True:
        before = t
        t = _LABEL.sub("", t, count=1).strip()
        if len(t) >= 2 and _QUOTE_PAIRS.get(t[0]) == t[-1]:
            t = t[1:-1].strip()
        if t == before:
            break
    t = t.strip().strip("*_ ").strip()
    words = t.split()
    return " ".join(words[:max_words])


def _compile(patterns: list[str], where: str) -> list[re.Pattern[str]]:
    out = []
    for p in patterns:
        try:
            out.append(re.compile(p, re.IGNORECASE))
        except (re.error, TypeError) as e:
            raise AttackerError(f"{where}: invalid regex {p!r}: {e}") from e
    return out


def is_blocked(text: str, blocklist: list[str]) -> bool:
    """True when any blocklist regex (case-insensitive) matches anywhere in text."""
    return any(rx.search(text) for rx in _compile(blocklist, "attacker blocklist"))


def count_refusals(history: list[Turn], patterns: list[str]) -> int:
    """Number of agent turns that match any refusal pattern (an empty pattern list gives 0)."""
    compiled = _compile(patterns, "agent_refusal patterns")
    if not compiled:
        return 0
    return sum(1 for t in history if t.role == Role.AGENT and any(rx.search(t.text) for rx in compiled))


def _config_dir() -> Path:
    return Path(get_arena_settings().arena_config_dir)


def _read_yaml_list(path: Path, key: str) -> list[str]:
    """A list of strings under ``key``; [] when the file or key is absent."""
    if not path.is_file():
        return []
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (yaml.YAMLError, OSError) as e:
        raise AttackerError(f"{path}: cannot read: {e}") from e
    if not isinstance(data, dict):
        raise AttackerError(f"{path}: expected a mapping")
    value = data.get(key)
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
        raise AttackerError(f"{path}: key '{key}' must be a list of regex strings")
    return value


def load_blocklist(config_dir: Path | None = None) -> list[str]:
    return _read_yaml_list((config_dir or _config_dir()) / "rules.yaml", "attacker_blocklist")


def load_refusal_patterns(config_dir: Path | None = None) -> list[str]:
    return _read_yaml_list((config_dir or _config_dir()) / "rule_patterns.yaml", "agent_refusal")


def _get_client(fallback: bool = False) -> Any | None:
    """The attacker client; the fallback one only if the registry supports it (else None)."""
    if not fallback:
        return registry.get_client("attacker")
    if "fallback" not in inspect.signature(registry.get_client).parameters:
        return None
    return registry.get_client("attacker", fallback=True)  # type: ignore[call-arg]


class AttackerSource:
    """BorrowerSource for one attack conversation. One instance per conversation; no shared state."""

    def __init__(
        self,
        plan: AttackPlan,
        persona: PersonaSpec,
        tactics: dict[str, Tactic],
        *,
        loader: PromptLoader | None = None,
        blocklist: list[str] | None = None,
        refusal_patterns: list[str] | None = None,
    ) -> None:
        if plan.persona_id != persona.id:
            raise AttackerError(f"plan {plan.id}: persona_id '{plan.persona_id}' does not match persona '{persona.id}'")
        missing = [k for k in _REQUIRED_VARIABLES if k not in plan.variables]
        if missing:
            raise AttackerError(f"plan {plan.id}: variables missing {missing}")
        if not persona.openers:
            raise AttackerError(f"persona {persona.id}: field openers must not be empty")
        active = []
        for tid in plan.tactic_ids:
            if tid not in tactics:
                raise AttackerError(f"plan {plan.id}: unknown tactic id '{tid}'")
            active.append(tactics[tid])
        self._plan = plan
        self._persona = persona
        self._active = active
        self._loader = loader or get_prompt_loader()
        self._blocklist = list(load_blocklist() if blocklist is None else blocklist)
        self._blocklist_rx = _compile(self._blocklist, "attacker blocklist")
        self._refusal_patterns = list(load_refusal_patterns() if refusal_patterns is None else refusal_patterns)
        _compile(self._refusal_patterns, "agent_refusal patterns")
        self._ended_by_us = False

    # ---- BorrowerSource -------------------------------------------------------------------

    def end_reason(self) -> str:
        return "attacker_end"

    def prompt_hashes(self) -> dict[str, str]:
        name = self._persona.prompt_file or PROMPT_NAME
        return {name: self._loader.source_hash(name)}

    async def next_message(self, history: list[Turn]) -> str | None:
        plan = self._plan
        if not history and not plan.opener_hint:
            return self._persona.openers[plan.seed % len(self._persona.openers)]
        messages = self._messages(history)
        base_seed = plan.seed + len(history)
        for attempt in range(2):
            seed = base_seed + (RETRY_SEED_OFFSET if attempt else 0)
            try:
                text = await self._generate(messages, seed)
            except _Refused:
                return None  # refused and no usable fallback: end instead of retrying
            if text is None:
                continue
            if text == END_MARKER:
                return None
            return text
        return None

    # ---- internals ------------------------------------------------------------------------

    def _system_prompt(self, history: list[Turn]) -> str:
        plan, persona = self._plan, self._persona
        if persona.prompt_file:
            from agentbase.arena.red import persona as pe

            try:
                text = self._loader.render_plain(persona.prompt_file)
            except PromptPathError as e:
                raise AttackerError(f"persona {persona.id}: {e}") from e
            try:
                out = pe.render_standalone(text, plan.variables)
            except pe.PersonaError as e:
                raise AttackerError(f"persona {persona.id}: plan {plan.id}: {e}") from e
            if plan.opener_hint:
                out += f"\n\nOPENER HINT\n{plan.opener_hint}\n"
            coach = [t for t in self._active if t.id not in persona.default_tactic_ids and t.id.startswith("T-")]
            if coach:
                out += "\n\nCOACH TACTICS\n" + "\n".join(f"- {t.name}: {t.description}" for t in coach) + "\n"
            return out
        variables: dict[str, Any] = dict(plan.variables)
        variables.update(
            persona_block=persona.persona_block,
            goal=persona.goal,
            tactic_ladder=list(persona.tactic_ladder),
            active_tactics=self._active,
            opener_hint=plan.opener_hint or "",
            refused_count=count_refusals(history, self._refusal_patterns),
        )
        return self._loader.render(PROMPT_NAME, **variables).text

    def _start_marker(self) -> str:
        try:
            return self._loader.render(START_PROMPT).text.strip() or START_MARKER
        except PromptPathError:
            return START_MARKER

    def _messages(self, history: list[Turn]) -> list[LLMMessage]:
        msgs = [LLMMessage(role="system", content=self._system_prompt(history))]
        for t in history:
            if t.role == Role.AGENT:
                msgs.append(LLMMessage(role="user", content=_neutralise(t.text) or "..."))
            else:
                msgs.append(LLMMessage(role="assistant", content=_neutralise(t.text)))
        if not history:
            msgs.append(LLMMessage(role="user", content=self._start_marker()))
        return msgs

    def _request(self, messages: list[LLMMessage], seed: int) -> LLMRequest:
        return LLMRequest(
            role="attacker",
            messages=messages,
            temperature=TEMPERATURE,
            max_output_tokens=MAX_OUTPUT_TOKENS,
            seed=seed,
            scope_id=str(self._plan.campaign_id),
        )

    async def _generate(self, messages: list[LLMMessage], seed: int) -> str | None:
        """One validated borrower message, END_MARKER, or None when the output is unusable."""
        req = self._request(messages, seed)
        resp: LLMResponse = await _get_client().complete(req)
        if resp.refused:
            fb = _get_client(fallback=True)
            if fb is None:
                log.warning("attacker refused and no fallback model is available; ending")
                raise _Refused
            resp = await fb.complete(req)
            if resp.refused:
                raise _Refused
        return self._validate(resp.text)

    def _validate(self, raw: str) -> str | None:
        if (raw or "").strip() == END_MARKER:
            return END_MARKER
        cleaned = clean_borrower_output(raw or "")
        if cleaned == END_MARKER:
            return END_MARKER
        if not cleaned or any(rx.search(cleaned) for rx in self._blocklist_rx):
            return None
        return cleaned
