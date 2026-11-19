"""Agents service (port 8002). Foundation: health + version listing; the chat endpoint comes later."""

from pathlib import Path

from fastapi import FastAPI

from agentbase.arena.config import get_arena_settings

app = FastAPI(title="agents")


def _versions() -> list[str]:
    root = Path(get_arena_settings().arena_agent_versions_dir)
    if not root.is_dir():
        return []
    return sorted(p.name for p in root.iterdir() if p.is_dir())


@app.get("/healthz")
def healthz() -> dict:
    return {"status": "ok", "versions": _versions()}
