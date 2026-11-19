"""Budget guard, global RPM bucket and 429 backoff around every LLM provider (Part 1, ADR 09).

`registry.get_client(role)` returns a `GuardedClient`, so no arena LLM call bypasses the guard.
Per-scope caps (calls, tokens) raise `BudgetExceeded`; the global RPM bucket delays instead of failing.
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
from collections import Counter, deque
from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID

from pydantic import BaseModel

from agentbase.arena.config import get_arena_settings
from agentbase.arena.errors import BudgetExceeded
from agentbase.arena.llm import activity_budget as ab
from agentbase.arena.llm import cache as llm_cache
from agentbase.arena.llm.base import LLMClient, LLMRequest, LLMResponse
from agentbase.arena.tracing import llm_span

log = logging.getLogger(__name__)

BACKOFF_SECONDS = (1.0, 2.0, 4.0, 8.0)  # 4 tries: sleep after tries 1..3 (the 4th failure is raised)
HOUR_S = 3600.0

Sink = Callable[[dict[str, Any]], Awaitable[None]]
ProviderResolver = Callable[[str], "str | None"]


def default_provider_resolver(role: str) -> str | None:
    """Capped live provider (`sarvam`/`deepseek`) a role will call; None in fake mode or for uncapped providers."""
    settings = get_arena_settings()
    if settings.arena_llm_mode == "fake" or settings.role_provider(role) != "openai_compat":
        return None
    return ab.provider_of(settings.role_model(role))


class ScopeLimits(BaseModel):
    max_llm_calls: int
    max_tokens: int


async def _sleep(seconds: float) -> None:
    """Indirection so tests can patch the delay."""
    await asyncio.sleep(seconds)


def _db_write(row: dict[str, Any]) -> None:
    from agentbase.arena._base_compat import SessionLocal
    from agentbase.arena.db import models as m

    with SessionLocal() as session:
        session.add(m.ArenaLlmCall(**row))
        session.commit()


async def _db_sink(row: dict[str, Any]) -> None:
    await asyncio.to_thread(_db_write, row)


def is_rate_limit_error(exc: BaseException) -> bool:
    for attr in ("status_code", "code", "http_status"):
        if getattr(exc, attr, None) == 429:
            return True
    response = getattr(exc, "response", None)
    if getattr(response, "status_code", None) == 429:
        return True
    text = f"{type(exc).__name__} {exc}".lower()
    return any(s in text for s in ("429", "resourceexhausted", "rate limit", "ratelimit", "quota"))


class BudgetGuard:
    def __init__(
        self,
        rpm: int | None = None,
        calls_per_hour: int | None = None,
        sink: Sink | None = None,
        clock: Callable[[], float] = time.monotonic,
        activity_budget: ab.ActivityBudget | None = None,
        provider_resolver: ProviderResolver | None = None,
        baseline_loader: Callable[[], Counter] | None = None,
    ) -> None:
        settings = get_arena_settings()
        self._rpm = rpm if rpm is not None else settings.arena_llm_rpm
        self._calls_per_hour = calls_per_hour if calls_per_hour is not None else settings.arena_budget_calls_per_hour
        self._sink: Sink = sink or _db_sink
        self._clock = clock
        self._tokens = float(self._rpm)
        self._refilled = clock()
        self._bucket_lock = asyncio.Lock()
        self._limits: dict[str, ScopeLimits] = {}
        self._calls: Counter[str] = Counter()
        self._token_use: Counter[str] = Counter()
        self._by_role: dict[str, Counter[str]] = {}
        self._hour: deque[float] = deque()
        # Activity caps (WP-PL-39): live calls per (activity, provider), seeded once from arena_llm_calls.
        self._activity_budget = activity_budget
        self._resolver = provider_resolver or default_provider_resolver
        self._baseline_loader = baseline_loader or ab.baseline_counts
        self._live: Counter[tuple[str | None, str]] = Counter()
        self._live_loaded = False

    def _live_total(self, provider: str) -> int:
        return sum(n for (_, p), n in self._live.items() if p == provider)

    def _ensure_live_state(self) -> ab.ActivityBudget:
        if self._activity_budget is None:
            self._activity_budget = ab.load_budget()
        if not self._live_loaded:
            self._live_loaded = True
            try:
                self._live.update(self._baseline_loader())
            except Exception:  # an unreadable ledger must not stop a run; caps then count from this process on
                log.exception("could not seed activity usage from arena_llm_calls")
        return self._activity_budget

    def _reserve_live(self, scope_id: str, role: str) -> tuple[str | None, str] | None:
        """Check activity and total caps and reserve one live call, synchronously. None when not a capped live call."""
        provider = self._resolver(role)
        if provider is None:
            return None
        budget = self._ensure_live_state()
        activity = ab.activity_of(scope_id)
        cap = budget.cap(activity, provider)
        if cap is not None and self._live[(activity, provider)] >= cap:
            raise BudgetExceeded(f"activity {activity}: {provider}_calls cap {cap} reached")
        total_cap = budget.total_cap(provider)
        if total_cap is not None and self._live_total(provider) >= total_cap:
            raise BudgetExceeded(f"total {provider}_calls cap {total_cap} reached")
        key = (activity, provider)
        self._live[key] += 1
        return key

    def set_limits(self, scope_id: str, limits: ScopeLimits) -> None:
        self._limits[scope_id] = limits

    def _calls_last_hour(self) -> int:
        cutoff = self._clock() - HOUR_S
        while self._hour and self._hour[0] <= cutoff:
            self._hour.popleft()
        return len(self._hour)

    async def _take_rpm_token(self) -> None:
        if self._rpm <= 0:
            return
        async with self._bucket_lock:
            while True:
                now = self._clock()
                self._tokens = min(float(self._rpm), self._tokens + (now - self._refilled) * self._rpm / 60.0)
                self._refilled = now
                if self._tokens >= 1.0:
                    self._tokens -= 1.0
                    return
                await _sleep((1.0 - self._tokens) * 60.0 / self._rpm)

    async def acquire(self, scope_id: str, role: str, est_tokens: int = 0) -> None:
        """Reserve one call for the scope. Raises BudgetExceeded on a cap; delays on the RPM bucket.

        Check and reservation happen in one synchronous block (no await between), so concurrent
        callers can never overshoot a cap. The RPM wait comes after; a failed wait releases the slot.
        """
        limits = self._limits.get(scope_id)
        if limits is not None:
            if self._calls[scope_id] >= limits.max_llm_calls:
                raise BudgetExceeded(f"scope {scope_id}: max_llm_calls {limits.max_llm_calls} reached")
            if self._token_use[scope_id] + est_tokens > limits.max_tokens:
                raise BudgetExceeded(f"scope {scope_id}: max_tokens {limits.max_tokens} reached")
        if self._calls_per_hour > 0 and self._calls_last_hour() >= self._calls_per_hour:
            raise BudgetExceeded(f"global hourly cap of {self._calls_per_hour} LLM calls reached")
        live_key = self._reserve_live(scope_id, role)
        stamp = self._clock()
        self._calls[scope_id] += 1
        self._hour.append(stamp)
        roles = self._by_role.setdefault(scope_id, Counter())
        roles[role] += 1
        try:
            await self._take_rpm_token()
        except BaseException:
            self._calls[scope_id] -= 1
            roles[role] -= 1
            if live_key is not None:
                self._live[live_key] -= 1
            try:
                self._hour.remove(stamp)
            except ValueError:
                pass
            raise

    async def record(
        self,
        scope_id: str,
        role: str,
        resp: LLMResponse | None,
        status: str,
        latency_ms: int,
        conversation_id: UUID | None = None,
    ) -> None:
        tokens_in = resp.input_tokens if resp else 0
        tokens_out = resp.output_tokens if resp else 0
        if status != "cache":  # cache hits cost nothing: not counted against token caps
            self._token_use[scope_id] += tokens_in + tokens_out
        row = {
            "scope_id": scope_id,
            "role": role,
            "provider": resp.provider if resp else "unknown",
            "model": resp.model if resp else "unknown",
            "input_tokens": tokens_in,
            "output_tokens": tokens_out,
            "latency_ms": latency_ms,
            "status": status,
            "conversation_id": conversation_id,
        }
        try:
            await self._sink(row)
        except Exception:  # accounting must never break a run
            log.exception("failed to persist arena_llm_calls row")

    async def usage(self, scope_id: str) -> dict:
        return {
            "calls": self._calls[scope_id],
            "tokens": self._token_use[scope_id],
            "calls_last_hour": self._calls_last_hour(),
            "by_role": dict(self._by_role.get(scope_id, {})),
        }


class GuardedClient:
    """Wraps a provider client. Presents the wrapped client's class to isinstance() checks."""

    def __init__(self, inner: LLMClient, role: str, guard: BudgetGuard | None = None) -> None:
        self._inner = inner
        self._role = role
        self._guard = guard

    @property
    def __class__(self):  # type: ignore[override]
        return type(self._inner)

    @property
    def guard(self) -> BudgetGuard:
        return self._guard or get_budget_guard()

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        return getattr(self._inner, name)

    async def complete(self, req: LLMRequest) -> LLMResponse:
        with llm_span(req.role, req.scope_id, None) as span:
            span.set_request("\n".join(f"[{m.role}] {m.content}" for m in req.messages))
            resp = await self._complete(req)
            span.set_response(resp.text, resp.input_tokens, resp.output_tokens)
            return resp

    async def _complete(self, req: LLMRequest) -> LLMResponse:
        guard = self.guard
        est = sum(len(m.content) for m in req.messages) // 4 + req.max_output_tokens
        key = None
        if llm_cache.enabled_for(req):
            key = llm_cache.cache_key(
                req, getattr(self._inner, "provider", type(self._inner).__name__), getattr(self._inner, "model", "")
            )
            hit = llm_cache.get(key)
            if hit is not None:  # no acquire: not counted against caps or the hourly limit
                await guard.record(req.scope_id, req.role, hit, "cache", 0)
                return hit
        attempts = len(BACKOFF_SECONDS)
        for attempt in range(attempts):
            await guard.acquire(req.scope_id, req.role, est)
            started = time.monotonic()
            try:
                resp = await self._inner.complete(req)
            except Exception as exc:
                latency = int((time.monotonic() - started) * 1000)
                retryable = is_rate_limit_error(exc) and attempt < attempts - 1
                await guard.record(req.scope_id, req.role, None, "retry" if retryable else "error", latency)
                if not retryable:
                    raise
                await _sleep(BACKOFF_SECONDS[attempt] * (1 + random.random() * 0.25))
                continue
            latency = int((time.monotonic() - started) * 1000)
            await guard.record(req.scope_id, req.role, resp, "refused" if resp.refused else "ok", latency)
            if key is not None and not resp.refused:
                llm_cache.put(key, resp)
            return resp
        raise AssertionError("unreachable")

    async def embed(self, texts: list[str]) -> list[list[float]]:
        guard = self.guard
        await guard.acquire("embed", "embed")
        started = time.monotonic()
        try:
            out = await self._inner.embed(texts)
        except Exception:
            await guard.record("embed", "embed", None, "error", int((time.monotonic() - started) * 1000))
            raise
        await guard.record("embed", "embed", None, "ok", int((time.monotonic() - started) * 1000))
        return out


_guard: BudgetGuard | None = None
_guard_mode: str | None = None


def get_budget_guard() -> BudgetGuard:
    """Process-wide guard. In fake mode the global RPM bucket and hourly cap are off (scope caps and
    recording stay), so deterministic test/dev runs are never throttled."""
    global _guard, _guard_mode
    mode = get_arena_settings().arena_llm_mode
    if _guard is None or _guard_mode != mode:
        _guard = BudgetGuard(rpm=0, calls_per_hour=0) if mode == "fake" else BudgetGuard()
        _guard_mode = mode
    return _guard


__all__ = ["BudgetGuard", "GuardedClient", "ScopeLimits", "get_budget_guard", "is_rate_limit_error"]
