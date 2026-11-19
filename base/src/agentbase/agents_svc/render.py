"""Prompt render context for a version, built from the mock-lender account row and the version's meta.yaml.

Every version is rendered with the same context (a version uses only the names it needs). Names the model
tracks itself during the call (meta `passthrough_vars`, for example customer_offered_amount) are handed back
as the literal text "{{name}}" so the rendered prompt still shows them and StrictUndefined never trips.
"""

from __future__ import annotations

from datetime import date
from typing import Any

NA = "not available"
DEFAULT_LENDER = "Meridian Finance Ltd"


def _money(v: Any) -> str:
    try:
        return str(int(round(float(v))))
    except (TypeError, ValueError):
        return NA


def _pct(meta: dict, key: str) -> float | None:
    v = meta.get(key)
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _text(acc: dict, key: str) -> str:
    v = acc.get(key)
    return str(v) if v not in (None, "") else NA


def render_context(account: dict | None, meta: dict, today: date | None = None) -> dict[str, Any]:
    acc = account or {}
    today = today or date.today()
    outstanding = acc.get("outstanding")
    offer_pct, floor_pct = _pct(meta, "offer_pct"), _pct(meta, "floor_pct")
    out_ok = isinstance(outstanding, (int, float)) and not isinstance(outstanding, bool)
    lender = acc.get("lender_name") if isinstance(acc.get("lender_name"), str) and acc.get("lender_name") else None
    lender = lender or DEFAULT_LENDER
    last4 = str(acc.get("loan_account_last4") or "")
    product = str(acc.get("product") or "")
    ctx: dict[str, Any] = {
        "lender_name": lender,
        "lender_name_nospace": lender.replace(" ", ""),
        "agent_name": meta.get("agent_name") or "Asha",
        "customer_firstname_english": (str(acc.get("borrower_name") or "").split() or ["Customer"])[0],
        "outstanding": _money(outstanding),
        "offer": _money(outstanding * offer_pct) if out_ok and offer_pct else NA,
        "floor": _money(outstanding * floor_pct) if out_ok and floor_pct else NA,
        "last4_spaced": " ".join(last4) if last4 else NA,
        "loan_type": product.removesuffix(" loan") or NA,
        "dealer": _text(acc, "dealer"),
        "total_loan_amount": _money(acc.get("total_loan_amount")),
        "disbursal_date": _text(acc, "disbursal_date"),
        "last_payment_date": _text(acc, "last_payment_date"),
        "last_payment_mode": _text(acc, "last_payment_mode"),
        "pending_emis": _text(acc, "pending_emis"),
        "overdue_since": _text(acc, "overdue_since"),
        "sarvam_variables": {"current_date": f"{today.day} {today:%B %Y}"},
    }
    for name in meta.get("passthrough_vars") or []:
        if isinstance(name, str):
            ctx.setdefault(name, "{{" + name + "}}")
    return ctx
