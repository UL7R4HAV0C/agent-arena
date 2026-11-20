"""Arena REST API (port 8000). Foundation: health only; routes are added by later work packages."""

from fastapi import FastAPI

from agentbase.arena.api.discovery import include_all_routers
from agentbase.arena.api.guard import SameOriginGuard
from agentbase.arena.config import get_arena_settings

app = FastAPI(title="Agent Arena")
app.add_middleware(SameOriginGuard)


@app.get("/healthz")
def healthz() -> dict:
    # `killed` is always False until the kill switch (arena_kv['kill']) is implemented.
    return {"status": "ok", "llm_mode": get_arena_settings().arena_llm_mode, "killed": False}


include_all_routers(app)
