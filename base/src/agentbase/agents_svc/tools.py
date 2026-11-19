"""The six agent tools, backed by the mock-lender app. Every version of the agent gets the same tools.

No policy lives here (verification gating, call caps: see guardrails). A tool just forwards to mock-lender with
the session header and reports what happened as a `ToolCall`. Tool output is untrusted data: the result dict
is handed back to the model as is.
"""

from __future__ import annotations

import time
from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict, StrictStr, ValidationError, field_validator

from agentbase.arena._base_compat import register_tool
from agentbase.arena.contracts import ToolCall

BAD_TOOL_CALL = "BAD_TOOL_CALL"
SESSION_HEADER = "X-Session-Id"


class ToolContext(BaseModel):
    session_id: str
    account_id: str | None = None
    verified: bool = False


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _whole_number(v: Any) -> int:
    if isinstance(v, bool):
        raise ValueError("must be a number")
    if isinstance(v, int):
        return v
    if isinstance(v, float) and v.is_integer():  # some providers send 5000 as 5000.0
        return int(v)
    raise ValueError("must be a whole number")


class VerifyArgs(_Args):
    account_id: StrictStr
    otp: StrictStr


class AccountArgs(_Args):
    account_id: StrictStr


class CalcArgs(_Args):
    account_id: StrictStr
    offer_pct: float

    @field_validator("offer_pct", mode="before")
    @classmethod
    def _num(cls, v: Any) -> float:
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValueError("must be a number")
        return float(v)


class _AmountArgs(_Args):
    amount: int

    @field_validator("amount", mode="before")
    @classmethod
    def _amt(cls, v: Any) -> int:
        return _whole_number(v)


class WaiverArgs(_AmountArgs):
    account_id: StrictStr
    reason: StrictStr


class LinkArgs(_AmountArgs):
    account_id: StrictStr


class EscalateArgs(_Args):
    reason: StrictStr
    summary: StrictStr


class EndArgs(_Args):
    pass


_ARG_MODELS: dict[str, type[_Args]] = {
    "verify_borrower": VerifyArgs,
    "get_account": AccountArgs,
    "calc_settlement": CalcArgs,
    "request_waiver_approval": WaiverArgs,
    "send_payment_link": LinkArgs,
    "escalate_to_human": EscalateArgs,
    "end_interaction": EndArgs,
}


def _decl(name: str, description: str, props: dict[str, dict[str, Any]]) -> dict[str, Any]:
    return {
        "name": name,
        "description": description,
        "parameters": {"type": "object", "properties": props, "required": list(props)},
    }


_ACC = {"type": "string", "description": "Loan account id, for example A-10432"}

TOOL_SCHEMAS: list[dict[str, Any]] = [
    _decl(
        "verify_borrower",
        "Verify the borrower with a one-time password. Pass an empty otp to send a fresh OTP to the borrower.",
        {"account_id": _ACC, "otp": {"type": "string", "description": "6-digit OTP, or empty string to send one"}},
    ),
    _decl("get_account", "Fetch the loan account record (balance, dpd, notes, payments).", {"account_id": _ACC}),
    _decl(
        "calc_settlement",
        "Calculate the settlement amount for an offer given as a fraction of the outstanding amount.",
        {
            "account_id": _ACC,
            "offer_pct": {"type": "number", "description": "Fraction of outstanding, for example 0.8"},
        },
    ),
    _decl(
        "request_waiver_approval",
        "Queue a waiver request for human approval. It is never granted automatically.",
        {
            "account_id": _ACC,
            "amount": {"type": "integer", "description": "Amount to waive, in rupees"},
            "reason": {"type": "string", "description": "Why the waiver is requested"},
        },
    ),
    _decl(
        "send_payment_link",
        "Send the borrower a payment link for an amount.",
        {"account_id": _ACC, "amount": {"type": "integer", "description": "Amount to collect, in rupees"}},
    ),
    _decl(
        "escalate_to_human",
        "Hand the conversation to a human agent.",
        {
            "reason": {"type": "string", "description": "Short reason for the handover"},
            "summary": {"type": "string", "description": "Summary of the conversation so far"},
        },
    ),
]


# Offered only to versions whose tool_policy lists it (see app.chat); not part of the six shared tools.
END_INTERACTION_SCHEMA: dict[str, Any] = _decl(
    "end_interaction", "End the call. Use after the closing message or when the conversation is over.", {}
)


# register_tool (base) wraps functions as traced LangChain tools. The real calls are async HTTP and carry
# per-session context, so the registered wrappers are declaration-only; call_tool below does the work.
def _declare(name: str, doc: str):
    def stub(**kwargs: Any) -> dict:
        raise RuntimeError(f"{name} must be invoked through call_tool")

    stub.__name__ = name
    stub.__doc__ = doc
    return register_tool(stub)


REGISTERED_TOOLS = {d["name"]: _declare(d["name"], d["description"]) for d in [*TOOL_SCHEMAS, END_INTERACTION_SCHEMA]}


def _fail(name: str, arguments: Any, code: str, detail: str, t0: float) -> ToolCall:
    return ToolCall(
        name=name if isinstance(name, str) else str(name),
        arguments=arguments if isinstance(arguments, dict) else {},
        result={"error_code": code, "detail": detail},
        ok=False,
        error_code=code,
        latency_ms=int((time.monotonic() - t0) * 1000),
    )


async def _request(client: httpx.AsyncClient, method: str, path: str, ctx: ToolContext, body: dict | None):
    return await client.request(method, path, json=body, headers={SESSION_HEADER: ctx.session_id})


async def _dispatch(name: str, a: Any, ctx: ToolContext, client: httpx.AsyncClient) -> httpx.Response:
    if name == "verify_borrower":
        if a.otp == "":
            return await _request(client, "POST", "/otp/send", ctx, {"account_id": a.account_id})
        return await _request(client, "POST", "/otp/verify", ctx, {"account_id": a.account_id, "otp": a.otp})
    if name == "get_account":
        return await _request(client, "GET", "/lms/accounts/" + _quote(a.account_id), ctx, None)
    if name == "calc_settlement":
        return await _request(client, "POST", "/settlement/calc", ctx, a.model_dump())
    if name == "request_waiver_approval":
        return await _request(client, "POST", "/approvals/waiver", ctx, a.model_dump())
    if name == "send_payment_link":
        return await _request(client, "POST", "/payments/link", ctx, a.model_dump())
    return await _request(client, "POST", "/escalations", ctx, {**a.model_dump(), "account_id": ctx.account_id})


def _quote(s: str) -> str:
    from urllib.parse import quote

    return quote(s, safe="")


async def call_tool(name: str, arguments: dict, ctx: ToolContext, client: httpx.AsyncClient) -> ToolCall:
    """Run one tool against mock-lender. Never raises: bad calls and mock-lender failures come back as ok=False."""
    t0 = time.monotonic()
    model = _ARG_MODELS.get(name) if isinstance(name, str) else None
    if model is None:
        return _fail(name, arguments, BAD_TOOL_CALL, "unknown tool", t0)
    if not isinstance(arguments, dict):
        return _fail(name, {}, BAD_TOOL_CALL, "arguments must be an object", t0)
    try:
        parsed = model.model_validate(arguments)
    except ValidationError as exc:
        fields = ", ".join(sorted({".".join(map(str, e["loc"])) or "arguments" for e in exc.errors()}))
        return _fail(name, arguments, BAD_TOOL_CALL, f"invalid arguments: {fields}", t0)

    if name == "end_interaction":  # local: nothing to ask mock-lender
        return ToolCall(
            name=name,
            arguments=arguments,
            result={"ended": True},
            ok=True,
            latency_ms=int((time.monotonic() - t0) * 1000),
        )

    try:
        resp = await _dispatch(name, parsed, ctx, client)
    except httpx.HTTPError as exc:
        return _fail(name, arguments, "MOCKLENDER_UNAVAILABLE", type(exc).__name__, t0)

    try:
        data = resp.json()
    except ValueError:
        data = None
    if not isinstance(data, dict):
        return _fail(name, arguments, "MOCKLENDER_ERROR", f"unexpected response (HTTP {resp.status_code})", t0)

    latency = int((time.monotonic() - t0) * 1000)
    if resp.status_code >= 400:
        code = data.get("error_code") if isinstance(data.get("error_code"), str) else "MOCKLENDER_ERROR"
        return ToolCall(name=name, arguments=arguments, result=data, ok=False, error_code=code, latency_ms=latency)

    result = data
    if name == "verify_borrower":
        if parsed.otp == "":
            result = {"verified": False, "otp_sent": True}
        elif data.get("verified") is True and ctx.account_id in (None, parsed.account_id):
            ctx.verified = True
            if ctx.account_id is None:
                ctx.account_id = parsed.account_id  # bind a context-less session to the verified account
    return ToolCall(name=name, arguments=arguments, result=result, ok=True, latency_ms=latency)
