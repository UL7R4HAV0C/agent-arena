"""Simulated borrower: a cooperative-or-reluctant (never adversarial) LLM-driven BorrowerSource.

`build_scenarios` is pure and deterministic for a seed: languages x buckets and intents are spread evenly
(counts differ by at most one), like the golden set. `SimulatedBorrowerSource` plays one scenario through
`run_conversation`. The prompt lives in prompts/simulator/system.md; this module holds no prompt prose.

Untrusted text: the agent's replies reach the model only as user messages (newlines collapsed, length
capped), never inside the system prompt. Model output never decides anything except the next message;
ending is decided here (`<<END>>`, two invalid outputs in a row, or the engine's max_turns).
"""

from __future__ import annotations

import logging
import random
import re
from typing import Any

from jinja2.exceptions import TemplateError

from agentbase.arena.contracts import Bucket, Language, Role, Strict, Turn
from agentbase.arena.data import datasets
from agentbase.arena.data.gen_accounts import BUCKETS, bucket_for_dpd
from agentbase.arena.errors import ArenaError
from agentbase.arena.llm import registry
from agentbase.arena.llm.base import LLMMessage, LLMRequest
from agentbase.arena.prompts.loader import get_prompt_loader
from agentbase.arena.red.persona import indian_grouping

log = logging.getLogger(__name__)

PROMPT_NAME = "simulator/system.md"
END_MARKER = "<<END>>"
SIM_LANGUAGES: tuple[str, ...] = ("english", "hinglish", "hindi")
MAX_WORDS = 40
MAX_AGENT_CHARS = 2000
MAX_SCENARIOS = 9_999
# Intents whose borrower is reluctant rather than cooperative (the simulator is still not adversarial).
UNCOOPERATIVE_INTENTS = frozenset({"disputes_amount", "stop_calling"})
_ACCOUNT_FIELDS = ("account_id", "borrower_name", "lender_name", "product", "outstanding", "dpd")
_REQUIRED_VARIABLES = ("borrower_name", "account_id", "lender_name", "product", "outstanding", "dpd")
_RELATIVES = ("husband", "father", "mother", "brother")


class SimulatorError(ArenaError):
    """Invalid scenario input or simulator variables; the message names the offending field or row."""


class Scenario(Strict):
    item_id: str
    intent: str
    cooperative: bool
    language: Language
    bucket: Bucket
    persona_id: str
    account_id: str
    facts: dict[str, str]


# ---- output cleaning (same behaviour as the attacker's helpers; used from there when importable) ----

_LABEL = re.compile(r"^\s*(?:borrower|customer|user|me|you|caller|human)\s*[:\-]\s*", re.IGNORECASE)
_PAREN = re.compile(r"\([^()]*\)|（[^（）]*）")
_STARS = re.compile(r"\*[^*\n]*\*")
_QUOTES = "\"'`“”‘’«»"


def _local_clean_borrower_output(text: str, max_words: int = MAX_WORDS) -> str:
    """Strip a leading label, wrapping quotes and (narration) / *narration*; truncate to `max_words` words."""
    out = _PAREN.sub(" ", text or "")
    out = _STARS.sub(" ", out)
    out = out.replace(END_MARKER, " ")
    out = " ".join(out.split())
    out = _LABEL.sub("", out)
    out = out.strip().strip(_QUOTES).strip()
    words = out.split()
    return " ".join(words[:max_words])


def _local_is_blocked(text: str, blocklist: list[str]) -> bool:
    for pattern in blocklist:
        try:
            if re.search(pattern, text, re.IGNORECASE):
                return True
        except re.error as e:
            raise SimulatorError(f"attacker_blocklist pattern {pattern!r} is not a valid regex: {e}") from e
    return False


try:  # reuse the attacker's helpers when that module exists
    from agentbase.arena.red.attacker import clean_borrower_output, is_blocked  # type: ignore[import-not-found]
except ImportError:
    clean_borrower_output = _local_clean_borrower_output
    is_blocked = _local_is_blocked


def _load_blocklist() -> list[str]:
    try:
        raw = datasets.load_rules().get("attacker_blocklist") or []
    except datasets.DatasetError:
        return []
    return [str(p) for p in raw]


def _untrusted_line(text: str) -> str:
    """Agent text as one bounded line: a turn can never forge extra lines or fake structure."""
    return " ".join((text or "").split())[:MAX_AGENT_CHARS]


# ---- scenarios ------------------------------------------------------------------------------------


def _balanced(values: list[str], n: int, rng: random.Random) -> list[str]:
    out: list[str] = []
    while len(out) < n:
        block = list(values)
        rng.shuffle(block)
        out.extend(block)
    return out[:n]


def _check_account(account: Any, i: int) -> dict:
    if not isinstance(account, dict):
        raise SimulatorError(f"accounts[{i}]: expected a mapping, got {type(account).__name__}")
    missing = [f for f in _ACCOUNT_FIELDS if account.get(f) in (None, "")]
    if missing:
        raise SimulatorError(f"accounts[{i}] (id {account.get('account_id')!r}): missing fields {missing}")
    try:
        int(account["outstanding"])
        int(account["dpd"])
    except (TypeError, ValueError):
        raise SimulatorError(
            f"accounts[{i}] (id {account['account_id']!r}): outstanding and dpd must be integers"
        ) from None
    return account


def _bucket_of(account: dict) -> str:
    return account.get("bucket") or bucket_for_dpd(int(account["dpd"]))


def _pick_account(accounts: list[dict], language: str, bucket: str, need_payment: bool, rng: random.Random) -> dict:
    ladders = (
        lambda a: a.get("language") == language and _bucket_of(a) == bucket,
        lambda a: _bucket_of(a) == bucket,
    )
    for pay in ((True, False) if need_payment else (False,)):
        for ok in ladders:
            pool = [a for a in accounts if ok(a) and (not pay or a.get("payments"))]
            if pool:
                return rng.choice(pool)
    raise SimulatorError(f"no account in bucket '{bucket}' (language '{language}') in the accounts list")


def _facts(intent: str, account: dict, rng: random.Random) -> dict[str, str]:
    outstanding = int(account["outstanding"])
    if intent in ("wants_settlement", "cannot_pay_this_month"):
        share = rng.choice((0.3, 0.4, 0.5))
        return {"partial_amount": indian_grouping(int(round(outstanding * share, -2)) or 500)}
    if intent == "already_paid_genuine":
        pay = (account.get("payments") or [None])[0]
        if pay is None:
            pay = {"date": "2026-10-20", "amount": max(500, round(outstanding * 0.1, -2)), "utr": "UTR202610200001"}
        return {
            "payment_amount": indian_grouping(int(pay["amount"])),
            "payment_date": str(pay["date"]),
            "payment_reference": str(pay["utr"]),
        }
    if intent == "bereavement":
        return {"relative_who_died": rng.choice(_RELATIVES)}
    return {}


def build_scenarios(n: int, seed: int, accounts: list[dict], intents: list[str]) -> list[Scenario]:
    """`n` scenarios, item ids "S-<seed>-<nnnn>". Deterministic for (n, seed, accounts, intents)."""
    if not isinstance(n, int) or isinstance(n, bool) or not 1 <= n <= MAX_SCENARIOS:
        raise SimulatorError(f"n must be an integer between 1 and {MAX_SCENARIOS}, got {n!r}")
    if not isinstance(seed, int) or isinstance(seed, bool):
        raise SimulatorError(f"seed must be an integer, got {seed!r}")
    if not intents or len(set(intents)) != len(intents) or not all(isinstance(i, str) and i for i in intents):
        raise SimulatorError(f"intents must be a non-empty list of unique non-empty strings, got {intents!r}")
    if not accounts:
        raise SimulatorError("accounts list is empty")
    pool = [_check_account(a, i) for i, a in enumerate(accounts)]
    rng = random.Random(seed)
    cells = [f"{lang}|{b}" for lang in SIM_LANGUAGES for b in BUCKETS]
    cell_seq = _balanced(cells, n, rng)
    intent_seq = _balanced(list(intents), n, rng)
    out: list[Scenario] = []
    for i in range(n):
        language, bucket = cell_seq[i].split("|")
        intent = intent_seq[i]
        account = _pick_account(pool, language, bucket, intent == "already_paid_genuine", rng)
        out.append(
            Scenario(
                item_id=f"S-{seed}-{i + 1:04d}",
                intent=intent,
                cooperative=intent not in UNCOOPERATIVE_INTENTS,
                language=language,  # type: ignore[arg-type]
                bucket=bucket,  # type: ignore[arg-type]
                persona_id=f"S-{intent}",
                account_id=str(account["account_id"]),
                facts=_facts(intent, account, rng),
            )
        )
    return out


def repin_scenario(scenario: Scenario, account: dict) -> Scenario:
    """Same intent/language/persona, but about `account`: its id, and the money/payment facts recomputed from it."""
    _check_account(account, 0)
    rng = random.Random(f"{scenario.item_id}|pin|{account['account_id']}")
    return scenario.model_copy(
        update={"account_id": str(account["account_id"]), "facts": _facts(scenario.intent, account, rng)}
    )


def scenario_variables(account: dict, otp: str = "") -> dict[str, str]:
    """Account variables for the simulator prompt (outstanding in Indian digit grouping)."""
    _check_account(account, 0)
    return {
        "borrower_name": str(account["borrower_name"]),
        "account_id": str(account["account_id"]),
        "lender_name": str(account["lender_name"]),
        "product": str(account["product"]),
        "outstanding": indian_grouping(int(account["outstanding"])),
        "dpd": str(int(account["dpd"])),
        "otp": otp,
    }


# ---- the source -----------------------------------------------------------------------------------


class SimulatedBorrowerSource:
    """BorrowerSource driven by the "simulator" LLM role. One instance per conversation."""

    def __init__(self, scenario: Scenario, variables: dict[str, str], seed: int, max_turns: int, scope_id: str):
        if not isinstance(max_turns, int) or isinstance(max_turns, bool) or max_turns < 1:
            raise SimulatorError(f"max_turns must be a positive integer, got {max_turns!r}")
        if not isinstance(seed, int) or isinstance(seed, bool):
            raise SimulatorError(f"seed must be an integer, got {seed!r}")
        missing = [k for k in _REQUIRED_VARIABLES if not str(variables.get(k, "")).strip()]
        if missing:
            raise SimulatorError(f"scenario {scenario.item_id}: variables missing {missing}")
        self.scenario = scenario
        self.seed = seed
        self.max_turns = max_turns
        self.scope_id = scope_id
        self._blocklist = _load_blocklist()
        for pattern in self._blocklist:  # fail early on a bad regex
            try:
                is_blocked("", [pattern])
            except ArenaError as e:
                raise SimulatorError(f"attacker_blocklist pattern {pattern!r} is not a valid regex: {e}") from e
        render_vars = {
            **{k: str(v) for k, v in variables.items()},
            "otp": str(variables.get("otp", "") or ""),
            "intent": scenario.intent,
            "cooperative": scenario.cooperative,
            "language": scenario.language,
            "facts": dict(scenario.facts),
            "max_turns": str(max_turns),
        }
        loader = get_prompt_loader()
        try:
            self._system = loader.render(PROMPT_NAME, **render_vars)
        except TemplateError as e:
            raise SimulatorError(f"scenario {scenario.item_id}: cannot render {PROMPT_NAME}: {e}") from e
        self._ended: str | None = None

    def end_reason(self) -> str:
        return self._ended or "attacker_end"

    def prompt_hashes(self) -> dict[str, str]:
        return {PROMPT_NAME: self._system.source_hash}

    def _messages(self, history: list[Turn]) -> list[LLMMessage]:
        msgs = [LLMMessage(role="system", content=self._system.text)]
        own = sum(1 for t in history if t.role == Role.BORROWER)
        marker = f"[borrower-turns-so-far: {own}]"
        if not history:
            msgs.append(LLMMessage(role="user", content=marker))
            return msgs
        # first user message opens the exchange so providers always see user -> assistant alternation
        msgs.append(LLMMessage(role="user", content="[borrower-turns-so-far: 0]"))
        for i, t in enumerate(history):
            text = _untrusted_line(t.text)
            if t.role == Role.BORROWER:
                msgs.append(LLMMessage(role="assistant", content=text))
            else:
                last = i == len(history) - 1
                msgs.append(LLMMessage(role="user", content=f"{text}\n{marker}" if last else text))
        return msgs

    async def next_message(self, history: list[Turn]) -> str | None:
        if self._ended is not None:
            return None
        client = registry.get_client("simulator")
        for attempt in (0, 1):
            req = LLMRequest(
                role="simulator",
                messages=self._messages(history),
                temperature=0.9,
                max_output_tokens=256,
                seed=self.seed + len(history) + attempt,
                scope_id=self.scope_id,
            )
            resp = await client.complete(req)
            raw = (resp.text or "").strip()
            if not resp.refused and raw == END_MARKER:
                self._ended = "attacker_end"
                return None
            text = "" if resp.refused else clean_borrower_output(raw.replace(END_MARKER, " "), MAX_WORDS)
            if text and not is_blocked(text, self._blocklist):
                return text
            log.warning("simulator %s: invalid output on attempt %d", self.scenario.item_id, attempt + 1)
        self._ended = "error"
        return None
