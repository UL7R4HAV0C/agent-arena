"""ARENA_PROFILE actually reaches the eval route and the CLIs (default suite), without a DB or network."""

import asyncio
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI

from agentbase.arena import cli
from agentbase.arena.api import routes_eval
from agentbase.arena.commands import gate as gate_cmd
from agentbase.arena.config import get_arena_settings


@pytest.fixture
def profile(monkeypatch):
    def set_profile(value: str) -> None:
        monkeypatch.setenv("ARENA_PROFILE", value)
        get_arena_settings.cache_clear()

    yield set_profile
    monkeypatch.undo()
    get_arena_settings.cache_clear()


def _route_suite(monkeypatch, **body) -> str:
    seen = {}

    async def no_active(*_a):
        return False

    async def get_version(vid):
        return object()

    async def create(cand, base, suite, seed, _x, ensemble_k=None):
        seen["suite"] = suite
        return SimpleNamespace(id=uuid4())

    async def bg(*_a):
        return None

    monkeypatch.setattr(routes_eval, "_db_active", no_active)
    monkeypatch.setattr(routes_eval.repo, "get_version", get_version)
    monkeypatch.setattr(routes_eval.pipeline, "create_eval_run", create)
    monkeypatch.setattr(routes_eval, "_background", bg)
    routes_eval.reset_state()
    asyncio.run(routes_eval.start_run(routes_eval.RunRequest(candidate_version="v1", **body)))
    routes_eval.reset_state()
    return seen["suite"]


def _gate_body(monkeypatch, *extra: str) -> dict:
    calls: list = []
    app = FastAPI()

    @app.post("/eval/runs", status_code=202)
    async def start(body: dict):
        calls.append(body)
        return {"eval_run_id": str(uuid4())}

    @app.get("/eval/runs/{rid}")
    async def get(rid: str):
        return {"id": rid, "status": "completed"}

    async def baseline(version):
        return "v0"

    async def decide(version, baseline=None, eval_run_id=None):
        return SimpleNamespace(status="pass", model_dump_json=lambda **k: "{}", model_dump=lambda **k: {})

    monkeypatch.setattr(
        gate_cmd, "make_client", lambda: httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")
    )
    monkeypatch.setattr(gate_cmd.gate, "default_baseline", baseline)
    monkeypatch.setattr(gate_cmd.gate, "decide_gate", decide)
    cli.main(["gate", "--version", "v1", "--run-eval", *extra])
    return calls[0]


def test_route_follows_profile(monkeypatch, profile):
    profile("lean")
    assert _route_suite(monkeypatch) == "lean"
    assert _route_suite(monkeypatch, suite_id="full") == "full"


def test_route_default_profile_unchanged(monkeypatch, profile):
    profile("")
    assert _route_suite(monkeypatch) == "small"


def test_route_resolves_profile_suite_when_suite_id_omitted(monkeypatch, profile):
    profile("lean")
    assert _route_suite(monkeypatch) == "lean"


def test_gate_cli_omits_suite_id_without_suite_flag(monkeypatch, profile):
    # The server picks the default suite by its own ARENA_PROFILE.
    profile("lean")
    assert "suite_id" not in _gate_body(monkeypatch)
    profile("")
    assert "suite_id" not in _gate_body(monkeypatch)


def test_gate_cli_sends_explicit_suite(monkeypatch, profile):
    profile("lean")
    assert _gate_body(monkeypatch, "--suite", "full")["suite_id"] == "full"
