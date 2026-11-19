"""Optional MLflow tracing around guarded LLM calls (WP-PL-31).

Tracing is never a hard dependency: every MLflow interaction is wrapped, a failure is logged once and the
request carries on. `llm_span` is a no-op until `init_tracing` has succeeded.
"""

from __future__ import annotations

import logging
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

log = logging.getLogger(__name__)

JUDGE_TEXT_LIMIT = 2000  # judge prompts/outputs carry transcripts: keep only the head
TEXT_LIMIT = 20000

_enabled = False
_warned: set[str] = set()
current_session_id: ContextVar[str | None] = ContextVar("arena_trace_session_id", default=None)


@contextmanager
def session_scope(session_id: str | None) -> Iterator[None]:
    """Make `session_id` the default span session id for LLM calls made inside the block."""
    token = current_session_id.set(session_id)
    try:
        yield
    finally:
        current_session_id.reset(token)


def _mlflow() -> Any:
    import mlflow

    return mlflow


def _warn_once(key: str, exc: BaseException) -> None:
    if key in _warned:
        return
    _warned.add(key)
    log.warning("mlflow tracing %s failed (%s: %s); continuing without it", key, type(exc).__name__, exc)


def reset_tracing() -> None:
    """Turn tracing off and forget logged warnings (tests)."""
    global _enabled
    _enabled = False
    _warned.clear()


def tracing_enabled() -> bool:
    return _enabled


def init_tracing(service: str) -> bool:
    """Point MLflow at the tracking server. Returns False (logged once) when that fails; never raises."""
    global _enabled
    try:
        from agentbase.arena._base_compat import enable_tracing

        enable_tracing(service)
    except Exception as exc:
        _enabled = False
        _warn_once("init", exc)
        return False
    _enabled = True
    return True


class SpanHandle:
    """What `llm_span` yields. Always safe to call, whether or not tracing is on."""

    def __init__(self, role: str, span: Any = None) -> None:
        self._role = role
        self._span = span

    def _limit(self) -> int:
        return JUDGE_TEXT_LIMIT if self._role == "judge" else TEXT_LIMIT

    def _set(self, attrs: dict[str, Any]) -> None:
        if self._span is None:
            return
        try:
            self._span.set_attributes(attrs)
        except Exception as exc:
            _warn_once("span attributes", exc)

    def set_request(self, prompt: str) -> None:
        self._set({"prompt": prompt[: self._limit()]})

    def set_response(self, text: str, input_tokens: int, output_tokens: int) -> None:
        self._set(
            {
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "output": text[: self._limit()],
            }
        )


@contextmanager
def llm_span(role: str, scope_id: str, session_id: str | None = None) -> Iterator[SpanHandle]:
    """Span with tags role, scope_id, session_id, llm_mode. No-op when tracing is off or MLflow fails."""
    if not _enabled:
        yield SpanHandle(role)
        return
    sid = session_id or current_session_id.get() or ""
    cm = None
    span = None
    try:
        from agentbase.arena.config import get_arena_settings

        mode = get_arena_settings().arena_llm_mode
        tags = {"role": role, "scope_id": scope_id, "session_id": sid, "llm_mode": mode}
        from agentbase.arena.prompt_registry import prompt_tag_for_role

        tags.update(prompt_tag_for_role(role))
        mlflow = _mlflow()
        cm = mlflow.start_span(name=f"llm.{role}", span_type="LLM")
        span = cm.__enter__()
        span.set_attributes(tags)
        mlflow.update_current_trace(tags=tags)
    except Exception as exc:
        _warn_once("span start", exc)
        if cm is not None and span is not None:
            _close(cm, (None, None, None))
        cm = span = None
    exc_info: tuple[Any, Any, Any] = (None, None, None)
    try:
        yield SpanHandle(role, span)
    except BaseException:
        exc_info = sys.exc_info()
        raise
    finally:
        if cm is not None:
            _close(cm, exc_info)


def _close(cm: Any, exc_info: tuple[Any, Any, Any]) -> None:
    try:
        cm.__exit__(*exc_info)
    except Exception as exc:
        _warn_once("span end", exc)
