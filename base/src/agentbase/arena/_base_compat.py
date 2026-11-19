"""Single place that records where the arena imports pre-existing `agentbase` pieces from.

All arena code imports base symbols from HERE and nowhere else, so a rename in `base/` is a one-file fix.
Imports are lazy (PEP 562) so importing this module stays cheap (no LangChain/MLflow import until used).

Verified against the real base on 2026-11-19:
    get_llm          agentbase.llm.factory.get_llm
    register_tool    agentbase.tools.registry.register_tool   (NOTE: its `call_trace` is global and not
                                                               concurrency-safe; never use it per session)
    enable_tracing   agentbase.llm.tracing.enable_tracing
    Base             agentbase.db.models.Base                 (also used by alembic/env.py)
    engine           agentbase.db.session.engine
    SessionLocal     agentbase.db.session.SessionLocal
    get_session      agentbase.db.session.get_session
    settings         agentbase.config.settings                (base settings: database_url, mlflow_tracking_uri, ...)
"""

from importlib import import_module
from typing import Any

_SOURCES: dict[str, tuple[str, str]] = {
    "get_llm": ("agentbase.llm.factory", "get_llm"),
    "register_tool": ("agentbase.tools.registry", "register_tool"),
    "enable_tracing": ("agentbase.llm.tracing", "enable_tracing"),
    "Base": ("agentbase.db.models", "Base"),
    "engine": ("agentbase.db.session", "engine"),
    "SessionLocal": ("agentbase.db.session", "SessionLocal"),
    "get_session": ("agentbase.db.session", "get_session"),
    "settings": ("agentbase.config", "settings"),
}

__all__ = sorted(_SOURCES)


def __getattr__(name: str) -> Any:
    try:
        module_name, attr = _SOURCES[name]
    except KeyError:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from None
    value = getattr(import_module(module_name), attr)
    globals()[name] = value
    return value
