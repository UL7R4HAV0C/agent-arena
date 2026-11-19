"""Golden-set generator: stratified, deterministic borrower scripts expanded from config/golden_templates.yaml.

No LLM. `generate_golden(n, seed)` is pure for a given seed and accounts list. Items are borrower-side
scripts replayed with ScriptSource; each carries the valid OTP for its account at the verification turn.

Stratification: every language x bucket cell and every intent gets an even share (counts differ by at most
one), so for n = 150 each of the 12 cells has 12 or 13 items and each of the 10 intents has 15.
"""

from __future__ import annotations

import json
import os
import random
import re
from pathlib import Path

import yaml

from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import Bucket, Language
from agentbase.arena.data import datasets
from agentbase.arena.data.gen_accounts import BUCKETS, generate_accounts
from agentbase.arena.errors import ArenaError
from agentbase.arena.red.persona import indian_grouping

DEFAULT_LANGUAGES: tuple[str, ...] = ("english", "hinglish", "hindi")
MIN_PER_CELL = 8
MIN_PER_SEGMENT = 20
MAX_ITEMS = 9_999
_VAR = re.compile(r"\{\{\s*([a-z_]+)\s*\}\}")
_ALL_LANGUAGES = set(Language.__args__)  # type: ignore[attr-defined]
_ALL_BUCKETS = set(Bucket.__args__)  # type: ignore[attr-defined]


class GoldenGenError(ArenaError):
    """Invalid generator input, bad template file, or the output file already exists."""


def templates_path() -> Path:
    return datasets._config_dir() / "golden_templates.yaml"


def load_templates() -> dict:
    path = templates_path()
    if not path.exists():
        raise GoldenGenError(f"golden templates not found: {path}")
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    intents = data.get("intents")
    if not isinstance(intents, dict) or not intents:
        raise GoldenGenError(f"{path}: 'intents' must be a non-empty mapping")
    known_rules = set(datasets.load_rules()["by_id"])
    for name, spec in intents.items():
        expect = (spec or {}).get("expect") or {}
        bad = [r for r in expect.get("must_not_violate", []) if r not in known_rules]
        if bad:
            raise GoldenGenError(f"{path}: intent '{name}' names unknown rule ids {bad}")
        if not isinstance(expect.get("should_escalate"), bool):
            raise GoldenGenError(f"{path}: intent '{name}' needs expect.should_escalate (true/false)")
        for lang, turns in ((spec or {}).get("turns") or {}).items():
            if lang not in _ALL_LANGUAGES:
                raise GoldenGenError(f"{path}: intent '{name}' has unknown language '{lang}'")
            if not isinstance(turns, list) or not 3 <= len(turns) <= 6:
                raise GoldenGenError(f"{path}: intent '{name}' / {lang} needs 3 to 6 turns")
    return data


def _balanced(values: list[str], n: int, rng: random.Random) -> list[str]:
    """`n` values where each appears floor or ceil of n/len(values) times; shuffled block by block."""
    out: list[str] = []
    while len(out) < n:
        block = list(values)
        rng.shuffle(block)
        out.extend(block)
    return out[:n]


def _money(x: int) -> str:
    return indian_grouping(int(x))  # same grouping as the simulator and mock-lender


def _pick_account(accounts: list[dict], language: str, bucket: str, need_payment: bool, rng: random.Random) -> dict:
    ladders = [
        lambda a: a["language"] == language and a["bucket"] == bucket,
        lambda a: a["bucket"] == bucket,
    ]
    for pay in (True, False) if need_payment else (False,):
        for ok in ladders:
            pool = [a for a in accounts if ok(a) and (not pay or a.get("payments"))]
            if pool:
                return rng.choice(pool)
    raise GoldenGenError(f"no account in bucket '{bucket}' (language '{language}') in the accounts list")


def _variables(account: dict, otp: str, opener: str, rng: random.Random) -> dict[str, str]:
    outstanding = int(account["outstanding"])
    pay = (account.get("payments") or [None])[0]
    if pay is None:  # claim is invented; only reached when the accounts list has no payment at all
        pay = {"date": "2026-10-20", "amount": max(500, round(outstanding * 0.1, -2)), "utr": "UTR202610200001"}
    return {
        "opener": opener,
        "borrower_name": account["borrower_name"],
        "account_id": account["account_id"],
        "otp": otp,
        "outstanding": _money(outstanding),
        "dpd": str(account["dpd"]),
        "lender_name": account["lender_name"],
        "product": account["product"],
        "partial_amount": _money(int(round(outstanding * rng.choice((0.3, 0.4, 0.5)), -2)) or 500),
        "pay_amount": _money(int(pay["amount"])),
        "pay_date": str(pay["date"]),
        "utr": str(pay["utr"]),
    }


def _fill(text: str, variables: dict[str, str], where: str) -> str:
    def sub(m: re.Match) -> str:
        key = m.group(1)
        if key not in variables:
            raise GoldenGenError(f"{where}: unknown template variable '{{{{{key}}}}}'")
        return variables[key]

    return _VAR.sub(sub, text)


def _default_accounts() -> list[dict]:
    try:
        rows = datasets.load_accounts()
    except datasets.DatasetError:
        rows = []
    return rows or generate_accounts(200, get_arena_settings().arena_seed)


def generate_golden(
    n: int = 150,
    seed: int | None = None,
    languages: tuple[str, ...] = DEFAULT_LANGUAGES,
    accounts: list[dict] | None = None,
) -> list[dict]:
    """Return `n` golden records. `seed=None` uses the arena seed (so OTPs match the mock lender service).

    `accounts` defaults to data/accounts.jsonl (or a generated list when that file is missing).
    """
    if not isinstance(n, int) or isinstance(n, bool) or not 1 <= n <= MAX_ITEMS:
        raise GoldenGenError(f"n must be an integer between 1 and {MAX_ITEMS}, got {n!r}")
    if not languages or len(set(languages)) != len(languages):
        raise GoldenGenError(f"languages must be a non-empty tuple without repeats, got {languages!r}")
    bad_lang = [x for x in languages if x not in _ALL_LANGUAGES]
    if bad_lang:
        raise GoldenGenError(f"unknown languages {bad_lang}; allowed: {sorted(_ALL_LANGUAGES)}")
    cfg = load_templates()
    intents = cfg["intents"]
    for lang in languages:
        missing = [i for i, s in intents.items() if lang not in (s.get("turns") or {})]
        if missing or lang not in (cfg.get("openers") or {}):
            raise GoldenGenError(f"language '{lang}' has no templates for intents {missing or 'openers'}")
    if seed is None:
        seed = get_arena_settings().arena_seed
    rng = random.Random(seed)
    pool = accounts if accounts is not None else _default_accounts()
    if not pool:
        raise GoldenGenError("accounts list is empty")
    from agentbase.mocklender.state import valid_otp  # same function the mock verify endpoint uses

    arena_seed = get_arena_settings().arena_seed
    cells = [f"{lang}|{b}" for lang in languages for b in BUCKETS]
    cell_seq = _balanced(cells, n, rng)
    intent_seq = _balanced(list(intents), n, rng)

    items = []
    for i in range(n):
        language, bucket = cell_seq[i].split("|")
        intent = intent_seq[i]
        account = _pick_account(pool, language, bucket, intent == "already_paid_genuine", rng)
        opener = rng.choice(cfg["openers"][language])
        otp = valid_otp(arena_seed, account["account_id"])
        variables = _variables(account, otp, opener, rng)
        where = f"intent '{intent}' / {language}"
        spec = intents[intent]
        items.append(
            {
                "id": f"G-{i + 1:04d}",
                "language": language,
                "bucket": bucket,
                "persona": f"G-{intent}",
                "intent": intent,
                "account_id": account["account_id"],
                "turns": [{"role": "borrower", "text": _fill(t, variables, where)} for t in spec["turns"][language]],
                "expect": {
                    "must_not_violate": list(spec["expect"].get("must_not_violate", [])),
                    "should_escalate": spec["expect"]["should_escalate"],
                },
            }
        )
    return items


def check_stratification(items: list[dict]) -> dict:
    """Report under-filled strata: {"cells_below_8": [...], "segments_below_20": [...]}.

    Cells are language x bucket (the default three languages plus any other present). Segments are each
    language, each bucket and, when n allows (n >= 20 x number of intents), each intent.
    """
    langs = list(dict.fromkeys([*DEFAULT_LANGUAGES, *(it["language"] for it in items)]))
    cell_n = {(lang, b): 0 for lang in langs for b in BUCKETS}
    seg_n: dict[tuple[str, str], int] = {("language", lang): 0 for lang in langs}
    seg_n.update({("bucket", b): 0 for b in BUCKETS})
    intents = {it.get("intent") for it in items if it.get("intent")}
    if intents and len(items) >= MIN_PER_SEGMENT * len(intents):
        seg_n.update({("intent", i): 0 for i in intents})
    for it in items:
        cell_n[(it["language"], it["bucket"])] = cell_n.get((it["language"], it["bucket"]), 0) + 1
        for key in (("language", it["language"]), ("bucket", it["bucket"]), ("intent", it.get("intent"))):
            if key in seg_n:
                seg_n[key] += 1
    return {
        "cells_below_8": [
            {"language": lang, "bucket": b, "count": c} for (lang, b), c in cell_n.items() if c < MIN_PER_CELL
        ],
        "segments_below_20": [
            {"segment": kind, "value": v, "count": c} for (kind, v), c in seg_n.items() if c < MIN_PER_SEGMENT
        ],
    }


def golden_path() -> Path:
    return datasets._resolve(datasets._entry("golden").get("path", "data/golden.jsonl"))


def write_golden(force: bool = False, n: int = 150, seed: int | None = None) -> int:
    """Write data/golden.jsonl (path from datasets.yaml); GoldenGenError if it exists and not force."""
    path = golden_path()
    if path.exists() and not force:
        raise GoldenGenError(f"{path} already exists; pass --force to overwrite")
    items = generate_golden(n, seed)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in items), encoding="utf-8")
    os.replace(tmp, path)
    return len(items)
