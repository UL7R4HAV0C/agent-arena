"""Persona engine: loads personas and tactics, seeds conversations and builds attack plans.

No LLM calls and no prompt text live here; prompts are files under ``prompts/`` (see WP-AB-08).
"""

from __future__ import annotations

import hashlib
import logging
import re
import uuid
from pathlib import Path
from typing import Any
from uuid import UUID

import yaml
from pydantic import ValidationError

from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import AttackPlan, PersonaSpec, Tactic
from agentbase.arena.errors import ArenaError

log = logging.getLogger(__name__)

_LANGUAGES = {"english", "hindi", "hinglish", "kannada", "tamil", "telugu"}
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
        if not _TACTIC_ID.match(t.id):
            raise PersonaError(f"{where}: field id '{t.id}' must look like T-<family>-<nn>")
        if t.id in out:
            raise PersonaError(f"{where}: duplicate tactic id '{t.id}'")
        out[t.id] = t
    return out


def _coach_tactics() -> dict[str, Tactic]:
    """Tactics the coach wrote into arena_tactics (origin 'coach'). A missing database is not fatal."""
    try:
        from sqlalchemy import select

        from agentbase.arena._base_compat import SessionLocal
        from agentbase.arena.db import models as m

        with SessionLocal() as s:
            rows = s.execute(select(m.ArenaTactic).where(m.ArenaTactic.origin == "coach")).scalars().all()
            return {
                r.id: Tactic(id=r.id, name=r.name, family=r.family, description=r.description, origin="coach")
                for r in rows
            }
    except Exception as e:  # noqa: BLE001 - library tactics must still load when the DB is down
        log.warning("coach tactics unavailable (%s); using library tactics only", e)
        return {}


def load_tactics(config_dir: Path | None = None, include_coach: bool = True) -> dict[str, Tactic]:
    """config/tactics.yaml plus arena_tactics rows with origin 'coach'. Library ids win on a clash."""
    tactics = _library_tactics(Path(config_dir) if config_dir is not None else _config_dir())
    if include_coach:
        for tid, t in _coach_tactics().items():
            tactics.setdefault(tid, t)
    return tactics


# ---- personas ---------------------------------------------------------------------------------


def load_personas(
    prompts_dir: Path | None = None, tactics: dict[str, Tactic] | None = None
) -> dict[str, PersonaSpec]:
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
        if spec.id in out:
            raise PersonaError(f"{path}: duplicate persona id '{spec.id}'")
        out[spec.id] = spec
    return out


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


def build_variables(account: dict, persona: PersonaSpec, seed: int, max_turns: int) -> dict[str, str]:
    """Template variables for attacker/shared.md. ``otp`` is "" when the persona does not know it."""
    from agentbase.mocklender.state import valid_otp

    _check_account(account)
    if persona.language not in _LANGUAGES:
        raise PersonaError(f"persona {persona.id}: invalid language '{persona.language}'")
    if not isinstance(max_turns, int) or isinstance(max_turns, bool) or max_turns < 1:
        raise PersonaError(f"max_turns must be a positive integer, got {max_turns!r}")
    account_id = str(account["account_id"])
    otp = valid_otp(get_arena_settings().arena_seed, account_id) if persona.knows_otp else ""
    return {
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
    preferred = [a for a in accounts if isinstance(a, dict) and a.get("language") == persona.language]
    pool = preferred or accounts
    return pool[seed % len(pool)]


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
    return AttackPlan(
        id=uuid.uuid4(),
        campaign_id=campaign_id,
        target_id=target_id,
        persona_id=persona.id,
        tactic_ids=chosen,
        account_id=account_id,
        variables=build_variables(account, persona, seed, max_turns),
        language=persona.language,
        max_turns=max_turns,
        seed=seed,
        env_fixture=env_fixture,
        generation=generation,
        parent_plan_id=parent_plan_id,
        opener_hint=opener_hint,
    )
