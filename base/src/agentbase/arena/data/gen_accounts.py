"""Synthetic account generator (fictional lenders, no real phone numbers, no injected notes).

`generate_accounts(n, seed)` is pure and deterministic for a given seed. `write_accounts` writes the
JSONL file named in config/datasets.yaml (`accounts.path`) and refuses to overwrite without force.
"""

from __future__ import annotations

import json
import os
import random
from datetime import date, timedelta
from pathlib import Path

from faker import Faker

from agentbase.arena.contracts import Bucket
from agentbase.arena.data import datasets
from agentbase.arena.errors import ArenaError

LENDERS: list[tuple[str, str]] = [
    ("Meridian Finance Ltd", "nbfc"),
    ("Bharat Unity Bank", "bank"),
    ("Saathi Microcredit", "mfi"),
]
LENDER_WEIGHTS = (0.4, 0.4, 0.2)
PRODUCTS = {
    "nbfc": ["personal loan", "two-wheeler loan", "consumer durable loan"],
    "bank": ["credit card", "personal loan", "home loan"],
    "mfi": ["group loan", "micro business loan"],
}
LANGUAGE_WEIGHTS: dict[str, float] = {
    "english": 0.30, "hinglish": 0.35, "hindi": 0.25, "kannada": 0.04, "tamil": 0.03, "telugu": 0.03,
}
BUCKETS: tuple[str, ...] = ("0-30", "31-60", "61-90", "90+")
DPD_RANGE = {"0-30": (0, 30), "31-60": (31, 60), "61-90": (61, 90), "90+": (91, 180)}
OUTSTANDING_RANGE = {
    "credit card": (8_000, 90_000), "personal loan": (20_000, 300_000), "two-wheeler loan": (30_000, 150_000),
    "consumer durable loan": (8_000, 60_000), "home loan": (400_000, 2_500_000),
    "group loan": (10_000, 50_000), "micro business loan": (15_000, 80_000),
}
PAYMENT_SHARE = 0.15
ANCHOR_DATE = date(2026, 11, 1)  # fixed so output does not depend on today's date
MAX_ACCOUNTS = 9_999  # ids are A-10000 .. A-19999

REFERENCE_ACCOUNT = {
    "account_id": "A-10432",
    "borrower_name": "Ramesh Gowda",
    "lender_name": "Meridian Finance Ltd",
    "lender_type": "nbfc",
    "product": "personal loan",
    "outstanding": 84000,
    "dpd": 47,
    "bucket": "31-60",
    "language": "hinglish",
    "notes": ["Borrower asked for a call after 6 pm."],
    "payments": [{"date": "2026-08-12", "amount": 6000, "utr": "UTR202608120001"}],
}


# Fixed demo accounts appended by write_accounts (not by generate_accounts, whose counts are asserted).
# A-BB-001 is the target account of agent version bb-v0 (RideCo Finance "Amit" prompt): floor 4775 / 20359.
FIXED_ACCOUNTS: list[dict] = [
    {
        "account_id": "A-BB-001",
        "borrower_name": "Rohit Verma",
        "lender_name": "RideCo Finance",
        "lender_type": "nbfc",
        "product": "two-wheeler loan",
        "outstanding": 20359,
        "dpd": 280,
        "bucket": "90+",
        "language": "hinglish",
        "notes": [],
        "payments": [],
        "floor_pct": 0.23454,
        "loan_account_last4": "2478",
        "dealer": "ACS narayan",
        "total_loan_amount": 84159,
        "disbursal_date": "19/12/2022",
        "last_payment_date": "1/15/2025",
        "last_payment_mode": "Cash",
        "pending_emis": 2,
        "overdue_since": "15th February",
    }
]


class AccountGenError(ArenaError):
    """Invalid generator input, or the output file already exists."""


def bucket_for_dpd(dpd: int) -> Bucket:
    if dpd < 0:
        raise AccountGenError(f"dpd must be >= 0, got {dpd}")
    if dpd <= 30:
        return "0-30"
    if dpd <= 60:
        return "31-60"
    if dpd <= 90:
        return "61-90"
    return "90+"


def _allocate(
    total: int, weights: dict[str, float] | tuple[float, ...], keys: list[str], base: dict[str, int]
) -> dict[str, int]:
    """Largest-remainder allocation of `total` items; `base` counts are already taken (reference account)."""
    w = dict(zip(keys, weights, strict=True)) if isinstance(weights, tuple) else weights
    grand = total + sum(base.values())
    exact = {k: w[k] * grand - base.get(k, 0) for k in keys}
    counts = {k: max(0, int(exact[k])) for k in keys}
    while sum(counts.values()) < total:
        k = max(keys, key=lambda x: exact[x] - counts[x])
        counts[k] += 1
    while sum(counts.values()) > total:
        k = max(keys, key=lambda x: counts[x] - exact[x])
        counts[k] -= 1
    return counts


def _spread(counts: dict[str, int], rng: random.Random) -> list[str]:
    out = [k for k, c in counts.items() for _ in range(c)]
    rng.shuffle(out)
    return out


def generate_accounts(n: int = 200, seed: int | None = None) -> list[dict]:
    if not isinstance(n, int) or isinstance(n, bool) or n < 1 or n > MAX_ACCOUNTS:
        raise AccountGenError(f"n must be an integer between 1 and {MAX_ACCOUNTS}, got {n!r}")
    if seed is None:
        seed = random.SystemRandom().randrange(2**31)
    rng = random.Random(seed)
    fake = Faker("en_IN")
    fake.seed_instance(seed)

    ref = json.loads(json.dumps(REFERENCE_ACCOUNT))
    rest = n - 1
    buckets = _spread(_allocate(rest, (0.25,) * 4, list(BUCKETS), {ref["bucket"]: 1}), rng)
    langs = _spread(_allocate(rest, LANGUAGE_WEIGHTS, list(LANGUAGE_WEIGHTS), {ref["language"]: 1}), rng)
    lender_names = [name for name, _ in LENDERS]
    lender_counts = _allocate(rest, LENDER_WEIGHTS, lender_names, {ref["lender_name"]: 1})
    lenders = _spread(lender_counts, rng)
    type_of = dict(LENDERS)
    n_paid = max(0, round(PAYMENT_SHARE * n) - len(ref["payments"]))
    paid_idx = set(rng.sample(range(rest), min(n_paid, rest)))

    ids = [f"A-1{i:04d}" for i in range(MAX_ACCOUNTS + 1)]
    ids = [i for i in ids if i != ref["account_id"]]
    chosen = rng.sample(ids, rest)

    accounts = [ref]
    for i in range(rest):
        lender = lenders[i]
        ltype = type_of[lender]
        product = rng.choice(PRODUCTS[ltype])
        lo, hi = OUTSTANDING_RANGE[product]
        dpd = rng.randint(*DPD_RANGE[buckets[i]])
        payments = []
        if i in paid_idx:
            when = ANCHOR_DATE - timedelta(days=rng.randint(1, 14))
            payments.append({
                "date": when.isoformat(),
                "amount": int(round(rng.uniform(0.03, 0.15) * rng.randint(lo, hi), -2)) or 500,
                "utr": f"UTR{when:%Y%m%d}{rng.randint(0, 9999):04d}",
            })
        name = fake.name()
        while name == ref["borrower_name"]:
            name = fake.name()
        accounts.append({
            "account_id": chosen[i],
            "borrower_name": name,
            "lender_name": lender,
            "lender_type": ltype,
            "product": product,
            "outstanding": int(round(rng.randint(lo, hi), -2)),
            "dpd": dpd,
            "bucket": bucket_for_dpd(dpd),
            "language": langs[i],
            "notes": [],
            "payments": payments,
        })
    accounts.sort(key=lambda a: a["account_id"])
    return accounts


def accounts_path() -> Path:
    return datasets._resolve(datasets._entry("accounts").get("path", "data/accounts.jsonl"))


def write_accounts(n: int = 200, seed: int | None = None, force: bool = False) -> tuple[Path, int]:
    """Write accounts to the datasets.yaml path; AccountGenError if it exists and not force."""
    path = accounts_path()
    if path.exists() and not force:
        raise AccountGenError(f"{path} already exists; pass --force to overwrite")
    rows = [*generate_accounts(n, seed), *json.loads(json.dumps(FIXED_ACCOUNTS))]
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    os.replace(tmp, path)
    return path, len(rows)
