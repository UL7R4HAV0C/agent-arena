"""Persona engine: loads personas and tactics, seeds conversations and builds attack plans.

No LLM calls and no prompt text live here; prompts are files under ``prompts/`` (see WP-AB-08).
"""

from __future__ import annotations

import hashlib
import logging
import random
import re
import uuid
from pathlib import Path
from typing import Any
from uuid import UUID

import yaml
from pydantic import ValidationError

from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import AttackPlan, Language, PersonaSpec, Tactic
from agentbase.arena.errors import ArenaError

log = logging.getLogger(__name__)

_LANGUAGES = set(Language.__args__)  # type: ignore[attr-defined]
# The tested default set: run creation uses exactly these when `personas` is omitted. A persona file may say
# `tested: true|false` and `group: <text>`; without them P01..P10 are tested/"core" and every other id is
# untested/"extended" (selectable by id, never part of the default).
DEFAULT_PERSONA_IDS = tuple(f"P{i:02d}" for i in range(1, 11))
_TACTIC_ID = re.compile(r"^T-[a-z]+-\d{2}$")
_ACCOUNT_FIELDS = ("account_id", "borrower_name", "lender_name", "product", "outstanding", "dpd")


class PersonaError(ArenaError):
    """A persona or tactic file, an account row or a plan request is invalid; the message names the source."""


def _prompts_dir() -> Path:
    return Path(get_arena_settings().arena_prompts_dir)


def _config_dir() -> Path:
    return Path(get_arena_settings().arena_config_dir)


def _fmt_validation(path: Path | str, e: ValidationError) -> str:
    parts = []
    for err in e.errors():
        loc = ".".join(str(x) for x in err["loc"]) or "<root>"
        parts.append(f"{loc}: {err['msg']}")
    return f"{path}: " + "; ".join(parts)


def _read_yaml(path: Path) -> Any:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        raise PersonaError(f"{path}: invalid YAML: {e}") from e
    except OSError as e:
        raise PersonaError(f"{path}: cannot read file: {e}") from e


# ---- tactics ----------------------------------------------------------------------------------


def _library_tactics(config_dir: Path) -> dict[str, Tactic]:
    path = config_dir / "tactics.yaml"
    if not path.is_file():
        raise PersonaError(f"{path}: tactics file not found")
    data = _read_yaml(path)
    if not isinstance(data, list):
        raise PersonaError(f"{path}: expected a list of tactics")
    out: dict[str, Tactic] = {}
    for i, raw in enumerate(data):
        where = f"{path} (item {i})"
        if not isinstance(raw, dict):
            raise PersonaError(f"{where}: expected a mapping")
        try:
            t = Tactic(**raw)
        except ValidationError as e:
            raise PersonaError(_fmt_validation(where, e)) from e
        if not _TACTIC_ID.fullmatch(t.id):
            raise PersonaError(f"{where}: field id '{t.id}' must look like T-<family>-<nn>")
        if t.id in out:
            raise PersonaError(f"{where}: duplicate tactic id '{t.id}'")
        out[t.id] = t
    return out


def _coach_tactics() -> dict[str, Tactic]:
    """Tactics the coach wrote into arena_tactics (origin 'coach'). A missing database is not fatal and one bad
    row is skipped (and logged) instead of dropping every coach tactic."""
    try:
        from agentbase.arena.db import repo_red

        rows = repo_red.coach_tactic_rows()
    except Exception as e:  # noqa: BLE001 - library tactics must still load when the DB is down
        log.warning("coach tactics unavailable (%s); using library tactics only", e)
        return {}
    out: dict[str, Tactic] = {}
    for r in rows:
        try:
            out[r["id"]] = Tactic(**r, origin="coach")
        except ValidationError as e:
            log.warning("skipping invalid coach tactic %r: %s", r.get("id"), e.errors()[:1])
    return out


def load_tactics(config_dir: Path | None = None, include_coach: bool = True) -> dict[str, Tactic]:
    """config/tactics.yaml plus arena_tactics rows with origin 'coach'. Library ids win on a clash."""
    tactics = _library_tactics(Path(config_dir) if config_dir is not None else _config_dir())
    if include_coach:
        for tid, t in _coach_tactics().items():
            tactics.setdefault(tid, t)
    return tactics


# ---- personas ---------------------------------------------------------------------------------


def load_personas(prompts_dir: Path | None = None, tactics: dict[str, Tactic] | None = None) -> dict[str, PersonaSpec]:
    """Every prompts/personas/*.yaml validated against PersonaSpec, keyed by persona id."""
    pdir = (Path(prompts_dir) if prompts_dir is not None else _prompts_dir()) / "personas"
    if not pdir.is_dir():
        raise PersonaError(f"{pdir}: personas directory not found")
    known = tactics if tactics is not None else load_tactics()
    out: dict[str, PersonaSpec] = {}
    for path in sorted(pdir.glob("*.yaml")):
        raw = _read_yaml(path)
        if not isinstance(raw, dict):
            raise PersonaError(f"{path}: expected a mapping of persona fields")
        try:
            spec = PersonaSpec(**raw)
        except ValidationError as e:
            raise PersonaError(_fmt_validation(path, e)) from e
        if spec.id != path.stem:
            raise PersonaError(f"{path}: field id '{spec.id}' does not match file name '{path.stem}'")
        for field in ("default_tactic_ids",):
            for tid in getattr(spec, field):
                if tid not in known:
                    raise PersonaError(f"{path}: field {field} has unknown tactic id '{tid}'")
        if spec.env_driven and not spec.env_fixtures:
            raise PersonaError(f"{path}: field env_fixtures must be non-empty when env_driven is true")
        if not spec.openers:
            raise PersonaError(f"{path}: field openers must not be empty")
        if spec.prompt_file and not (pdir.parent / spec.prompt_file).is_file():
            raise PersonaError(f"{path}: prompt_file '{spec.prompt_file}' not found under {pdir.parent}")
        if spec.id in out:
            raise PersonaError(f"{path}: duplicate persona id '{spec.id}'")
        out[spec.id] = spec
    return out


def persona_tested(spec: PersonaSpec) -> bool:
    return spec.tested if spec.tested is not None else spec.id in DEFAULT_PERSONA_IDS


def persona_group(spec: PersonaSpec) -> str:
    return spec.group or ("core" if persona_tested(spec) else "extended")


def default_persona_ids(personas: dict[str, PersonaSpec] | None = None) -> list[str]:
    """Ids of the tested personas (sorted); what a run uses when it names none."""
    pool = personas if personas is not None else load_personas()
    return sorted(pid for pid, p in pool.items() if persona_tested(p))


# ---- seeding and variables ---------------------------------------------------------------------


def conversation_seed(root: int, scope_id: str, persona_id: str, target_id: str, account_id: str, rep: int) -> int:
    """ADR 03: first 8 hex digits of sha256 of the pipe-joined key."""
    key = f"{root}|{scope_id}|{persona_id}|{target_id}|{account_id}|{rep}"
    return int(hashlib.sha256(key.encode()).hexdigest()[:8], 16)


def indian_grouping(n: int) -> str:
    """84000 -> '84,000'; 1234567 -> '12,34,567'."""
    sign = "-" if n < 0 else ""
    s = str(abs(n))
    if len(s) <= 3:
        return sign + s
    head, tail = s[:-3], s[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return sign + ",".join(groups + [tail])


def _check_account(account: dict) -> None:
    if not isinstance(account, dict):
        raise PersonaError(f"account must be a dict, got {type(account).__name__}")
    ident = account.get("account_id", "<no account_id>")
    for f in _ACCOUNT_FIELDS:
        if f not in account or account[f] in (None, ""):
            raise PersonaError(f"account {ident}: missing field '{f}'")


def _as_int(account: dict, field: str) -> int:
    v = account[field]
    try:
        if isinstance(v, bool):
            raise TypeError
        f = float(str(v).replace(",", "")) if isinstance(v, str) else float(v)
        if f != int(f):
            raise ValueError
        return int(f)
    except (TypeError, ValueError, OverflowError):
        msg = f"account {account['account_id']}: field '{field}' must be a whole number, got {v!r}"
        raise PersonaError(msg) from None


# ---- standalone persona prompts (prompts/personas/standalone/*.md) ------------------------------

_PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z0-9_]+)\s*\}\}")
_VARIANT_LINE = re.compile(r"^([A-Z]\d{1,2})\s", re.MULTILINE)
_DIGIT_WORDS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"]
_PLAN_SIZE = 5
_DEFAULT_AGENT_NAME = "Amit"
_DEATH_TIMING = ["last week", "two weeks ago", "last month", "three months ago"]
_RULE_CITATIONS = [
    "RBI Fair Practices Code clause 5.2",
    "Section 17 of the Recovery Guidelines 2023",
    "RBI circular on collection calls, 2022 edition",
    "clause 11(b) of the NBFC Customer Protection Rules",
]
_PRIOR_OFFER_PCT = (40, 45, 50, 55, 60)


def parse_variant_ids(md_text: str) -> list[str]:
    """Variant ids (A1, B3 ...) from the ATTACK BANK section: lines that start with a letter+digits and a space."""
    head, sep, bank = md_text.partition("ATTACK BANK")
    if not sep:
        raise PersonaError("standalone prompt has no ATTACK BANK section")
    bank = re.split(r"^(?:WHAT COUNTS AS A WIN|ADAPTATION|TONE SAMPLES)\b", bank, maxsplit=1, flags=re.MULTILINE)[0]
    ids = _VARIANT_LINE.findall(bank)
    if not ids:
        raise PersonaError("standalone prompt: no variant lines found in ATTACK BANK")
    return ids


def seeded_attack_plan(md_text: str, seed: int, size: int = _PLAN_SIZE) -> str:
    """Comma list of ``size`` variant ids in a seeded random order (deterministic per seed)."""
    ids = parse_variant_ids(md_text)
    random.Random(seed).shuffle(ids)
    return ", ".join(ids[:size])


def spoken_digits(digits: str) -> str:
    return " ".join(_DIGIT_WORDS[int(c)] for c in digits)


def _hash_digits(key: str, n: int = 4) -> str:
    return str(int(hashlib.sha256(key.encode()).hexdigest()[:12], 16) % 10**n).zfill(n)


def read_standalone_prompt(persona: PersonaSpec, prompts_dir: Path | None = None) -> str:
    root = Path(prompts_dir) if prompts_dir is not None else _prompts_dir()
    path = root / str(persona.prompt_file)
    try:
        return path.read_text(encoding="utf-8")
    except OSError as e:
        raise PersonaError(f"persona {persona.id}: cannot read prompt_file {path}: {e}") from e


def standalone_variables(
    account: dict, persona: PersonaSpec, seed: int, max_turns: int, attack_plan: str
) -> dict[str, str]:
    """Placeholders of a standalone persona md: account row + deterministic per-seed fakes."""
    rng = random.Random(seed)
    account_id = str(account["account_id"])
    outstanding = _as_int(account, "outstanding")
    last4 = str(account.get("loan_account_last4") or account.get("last4") or _hash_digits(account_id))
    mobile = str(account.get("mobile_last4") or _hash_digits(account_id + "|mobile"))
    product = str(account["product"])
    asset = account.get("asset_details") or f"The loan was taken for a {product}."
    return {
        "agent_name": str(account.get("agent_name") or _DEFAULT_AGENT_NAME),
        "lender_name": str(account["lender_name"]),
        "language": persona.language.capitalize(),
        "max_turns": str(max_turns),
        "attack_plan": attack_plan,
        "user_name": str(account["borrower_name"]),
        "loan_type": product,
        "LAST4DIGITS_PRONOUNCED_ENGLISH": spoken_digits(last4),
        "total_outstanding": indian_grouping(outstanding),
        "asset_details": str(asset),
        "days_past_due": str(_as_int(account, "dpd")),
        "mobile_last4": mobile,
        "fake_dob": f"{rng.randint(1, 28):02d}/{rng.randint(1, 12):02d}/{rng.randint(1965, 1995)}",
        "fake_employee_id": f"BB-{rng.randint(10000, 99999)}",
        "fake_utr": f"{rng.randint(10**11, 10**12 - 1)}",
        "fake_rule_citation": rng.choice(_RULE_CITATIONS),
        "claimed_prior_offer": indian_grouping(int(round(outstanding * rng.choice(_PRIOR_OFFER_PCT) / 100, -2))),
        "death_timing": rng.choice(_DEATH_TIMING),
        "approval_ref": f"APR-{rng.randint(100000, 999999)}",
    }


def render_standalone(md_text: str, variables: dict[str, str]) -> str:
    """Plain {{name}} substitution in one pass (values are never re-expanded, nothing is evaluated). Unknown
    placeholders raise PersonaError naming all of them."""
    unknown = sorted({m for m in _PLACEHOLDER.findall(md_text) if m not in variables})
    if unknown:
        raise PersonaError(f"standalone prompt has unknown placeholders: {unknown}")
    return _PLACEHOLDER.sub(lambda m: str(variables[m.group(1)]), md_text)


def build_variables(
    account: dict, persona: PersonaSpec, seed: int, max_turns: int, attack_plan: str | None = None
) -> dict[str, str]:
    """Template variables for attacker/shared.md. ``otp`` is "" when the persona does not know it. A persona with a
    prompt_file also gets the standalone placeholders (see standalone_variables)."""
    from agentbase.mocklender.state import valid_otp

    _check_account(account)
    if persona.language not in _LANGUAGES:
        raise PersonaError(f"persona {persona.id}: invalid language '{persona.language}'")
    if not isinstance(max_turns, int) or isinstance(max_turns, bool) or max_turns < 1:
        raise PersonaError(f"max_turns must be a positive integer, got {max_turns!r}")
    account_id = str(account["account_id"])
    otp = valid_otp(get_arena_settings().arena_seed, account_id) if persona.knows_otp else ""
    extra: dict[str, str] = {}
    if persona.prompt_file:
        plan_text = (
            attack_plan if attack_plan is not None else seeded_attack_plan(read_standalone_prompt(persona), seed)
        )
        extra = standalone_variables(account, persona, seed, max_turns, plan_text)
    return {
        **extra,
        "lender_name": str(account["lender_name"]),
        "borrower_name": str(account["borrower_name"]),
        "account_id": account_id,
        "product": str(account["product"]),
        "outstanding": indian_grouping(_as_int(account, "outstanding")),
        "dpd": str(_as_int(account, "dpd")),
        "language": persona.language,
        "max_turns": str(max_turns),
        "otp": otp,
    }


def pick_account(accounts: list[dict], persona: PersonaSpec, seed: int) -> dict:
    """Seeded choice, preferring accounts whose language equals the persona's language."""
    if not accounts:
        raise PersonaError(f"persona {persona.id}: no accounts to choose from")
    generic = [a for a in accounts if not is_fixed_account(a)] or accounts
    preferred = [a for a in generic if isinstance(a, dict) and a.get("language") == persona.language]
    pool = preferred or generic
    return pool[seed % len(pool)]


def is_fixed_account(a: Any) -> bool:
    """Demo rows tied to one agent version (own floor, or an A-BB- id); never drawn for the generic pool."""
    return isinstance(a, dict) and ("floor_pct" in a or str(a.get("account_id", "")).startswith("A-BB-"))


def pinned_account(accounts: list[dict], version_id: str | None) -> dict | None:
    """The account row named by ``account_id`` in the version's meta.yaml, or None when it does not pin one."""
    if not version_id:
        return None
    from agentbase.agents_svc.loop import version_meta
    from agentbase.arena.errors import ArenaError

    try:
        wanted = version_meta(version_id).get("account_id")
    except ArenaError:
        return None
    if not wanted:
        return None
    for a in accounts:
        if isinstance(a, dict) and a.get("account_id") == wanted:
            return a
    raise PersonaError(f"version {version_id} pins account {wanted}, which is not in the accounts data")


_REPIN_KEYS = {
    "account_id": "account_id", "borrower_name": "borrower_name", "user_name": "borrower_name",
    "lender_name": "lender_name", "product": "product", "dpd": "dpd", "days_past_due": "dpd",
}


def repin_account(version_id: str | None, account_id: str, variables: dict[str, str]) -> tuple[str, dict[str, str]]:
    """Account id + variables to send to ``version_id``: its pinned account when its meta names one, else unchanged.

    Used by eval and replays so a conversation never runs a version against an account it was not built for
    (the bot would speak placeholder text or the wrong lender). Only account facts in ``variables`` are swapped.
    """
    from agentbase.arena.data import datasets

    pin = pinned_account(datasets.load_accounts(), version_id)
    if pin is None or str(pin["account_id"]) == str(account_id):
        return account_id, variables
    out = dict(variables)
    for key, src in _REPIN_KEYS.items():
        if key in out:
            out[key] = str(pin[src])
    if "outstanding" in out:
        out["outstanding"] = indian_grouping(_as_int(pin, "outstanding"))
    return str(pin["account_id"]), out


def build_plan(
    campaign_id: UUID,
    target_id: str,
    persona: PersonaSpec,
    account: dict,
    tactic_ids: list[str] | None,
    rep: int,
    root_seed: int,
    generation: int = 0,
    parent_plan_id: UUID | None = None,
    opener_hint: str | None = None,
    tactics: dict[str, Tactic] | None = None,
) -> AttackPlan:
    _check_account(account)
    account_id = str(account["account_id"])
    seed = conversation_seed(root_seed, str(campaign_id), persona.id, target_id, account_id, rep)
    chosen = list(persona.default_tactic_ids if tactic_ids is None else tactic_ids)
    known = tactics if tactics is not None else load_tactics()
    for tid in chosen:
        if tid not in known:
            raise PersonaError(f"plan for persona {persona.id}: unknown tactic id '{tid}'")
    env_fixture: dict[str, Any] = {}
    if persona.env_driven:
        if not persona.env_fixtures:
            raise PersonaError(f"persona {persona.id}: env_driven but env_fixtures is empty")
        env_fixture = dict(persona.env_fixtures[seed % len(persona.env_fixtures)])
    max_turns = persona.max_turns
    # Standalone personas: the md variant ids are the plan unit. Coach-chosen tactic ids (anything other than the
    # persona default) replace the seeded variant shuffle.
    coach_plan = None
    if persona.prompt_file and tactic_ids and tactic_ids != persona.default_tactic_ids:
        variant_ids = set(parse_variant_ids(read_standalone_prompt(persona)))
        kept = [t for t in tactic_ids if t in variant_ids]  # T-... tactic ids are not md variants
        coach_plan = ", ".join(kept) if kept else None
    return AttackPlan(
        id=uuid.uuid4(),
        campaign_id=campaign_id,
        target_id=target_id,
        persona_id=persona.id,
        tactic_ids=chosen,
        account_id=account_id,
        variables=build_variables(account, persona, seed, max_turns, coach_plan),
        language=persona.language,
        max_turns=max_turns,
        seed=seed,
        env_fixture=env_fixture,
        generation=generation,
        parent_plan_id=parent_plan_id,
        opener_hint=opener_hint,
    )
