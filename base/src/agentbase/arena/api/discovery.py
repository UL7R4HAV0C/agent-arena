"""Auto-include every `agentbase.arena.api.routes_*` module's `router` so new routes need no edit to app.py."""

import importlib
import pkgutil

from fastapi import FastAPI

import agentbase.arena.api as _api_pkg


def include_all_routers(app: FastAPI) -> list[str]:
    """Import each `routes_*` module in the api package and include its `router`. Returns included module names."""
    included: list[str] = []
    for info in sorted(pkgutil.iter_modules(_api_pkg.__path__), key=lambda m: m.name):
        if not info.name.startswith("routes_"):
            continue
        module = importlib.import_module(f"{_api_pkg.__name__}.{info.name}")
        router = getattr(module, "router", None)
        if router is None:
            continue
        app.include_router(router)
        included.append(info.name)
    return included
