# ruff: noqa: E501
"""Prompt registry tests: discovery, hash-gated sync, MLflow REST shape (MockTransport), hooks, API, CLI, page."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from agentbase.arena import prompt_registry as pr
from agentbase.arena.api import routes_prompts
from agentbase.arena.commands import prompts_cmd


@pytest.fixture
def tree(tmp_path, monkeypatch):
    prompts = tmp_path / "prompts"
    versions = tmp_path / "agent_versions"
    for rel, text in {
        "judge/system.md": "judge text",
        "attacker/shared.md": "attacker text",
        "personas/standalone/x.md": "persona text",
        "live_smoke/json_probe.md": "probe",
        "personas/P01.yaml": "id: P01",
    }.items():
        f = prompts / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)
    (versions / "v0").mkdir(parents=True)
    (versions / "v0" / "system_prompt.md").write_text("agent v0")
    monkeypatch.setenv("ARENA_PROMPTS_DIR", str(prompts))
    monkeypatch.setenv("ARENA_AGENT_VERSIONS_DIR", str(versions))
    be = pr.MemoryBackend()
    pr.set_backend(be)
    yield be, prompts, versions
    pr.set_backend(None)


def test_discover_names_and_kinds(tree):
    names = {i.name: i.kind for i in pr.discover()}
    assert names == {
        "arena.agent.v0": "agent",
        "arena.judge.system": "judge",
        "arena.attacker.shared": "attacker",
        "arena.personas.standalone.x": "persona",
        "arena.personas.P01": "persona",
        "arena.live_smoke.json_probe": "live_smoke",
    }


def test_sync_registers_once_then_only_on_change(tree):
    be, prompts, _ = tree
    first = pr.sync_all()
    assert len(first["registered"]) == 6 and first["errors"] == []
    second = pr.sync_all()
    assert second["registered"] == [] and len(second["unchanged"]) == 6
    (prompts / "judge" / "system.md").write_text("judge text v2")
    third = pr.sync_all()
    assert third["registered"] == [{"name": "arena.judge.system", "version": 2}]
    tags = be.prompts["arena.judge.system"][1]["tags"]
    assert tags["sha256"] == hashlib.sha256(b"judge text v2").hexdigest()
    assert tags["kind"] == "judge" and tags["source_path"] == "prompts/judge/system.md"


def test_dry_run_registers_nothing(tree):
    be, _, _ = tree
    rep = pr.sync_all(dry_run=True)
    assert len(rep["registered"]) == 6 and be.prompts == {}


def test_register_agent_version_hook_and_never_raises(tree):
    be, _, versions = tree
    (versions / "v1.1").mkdir()
    (versions / "v1.1" / "system_prompt.md").write_text("patched")
    assert pr.register_agent_version("v1.1") == 1
    assert "arena.agent.v1.1" in be.prompts
    assert pr.register_agent_version("missing") is None  # no file: swallowed

    class Broken(pr.MemoryBackend):
        def latest(self, name):
            raise httpx.ConnectError("down")

    assert pr.register_agent_version("v1.1", backend=Broken()) is None


def test_span_tag_uses_known_version(tree):
    assert pr.prompt_tag_for_role("judge") == {}
    pr.sync_all()
    assert pr.prompt_tag_for_role("judge") == {"prompt_name": "arena.judge.system", "prompt_version": "1"}
    assert pr.prompt_tag_for_role("agent") == {}


def test_rest_backend_calls_mlflow_shape():
    calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content) if req.content else None
        calls.append((req.method, req.url.path, body))
        if req.url.path.endswith(("/registered-models/create", "/model-versions/set-tag")):
            return httpx.Response(200, json={})
        if req.url.path.endswith("/model-versions/create"):
            return httpx.Response(200, json={"model_version": {"version": "3"}})
        if req.url.path.endswith("/model-versions/search"):
            return httpx.Response(
                200,
                json={
                    "model_versions": [
                        {"version": "2", "tags": [{"key": "sha256", "value": "a"}]},
                        {"version": "10", "tags": [{"key": "sha256", "value": "b"}]},
                    ]
                },
            )
        return httpx.Response(404)

    be = pr.MlflowRestBackend("http://m:5000", transport=httpx.MockTransport(handler))
    assert be.latest("p") == {"version": 10, "sha256": "b", "tags_ok": False}
    assert be.register("p", "text", {"sha256": "z"}) == 3
    create = calls[-2][2]
    assert create["tags"] == [{"key": pr.IS_PROMPT_TAG, "value": "true"}]
    ver = calls[-1][2]
    assert {"key": pr.TEXT_TAG, "value": "text"} in ver["tags"] and ver["name"] == "p"
    # SDK-compatible version tags, so mlflow.genai.load_prompt and the UI see a real prompt version
    assert {"key": pr.IS_PROMPT_TAG, "value": "true"} in ver["tags"] and {"key": pr.TYPE_TAG, "value": "text"} in ver[
        "tags"
    ]
    be.repair_tags("p")
    sets = [c[2] for c in calls if c[1].endswith("/model-versions/set-tag")]
    assert {(c["version"], c["key"]) for c in sets} == {
        (v, k) for v in ("2", "10") for k in (pr.IS_PROMPT_TAG, pr.TYPE_TAG)
    }


def test_api_routes(tree):
    app = FastAPI()
    app.include_router(routes_prompts.router)
    c = TestClient(app)
    assert c.post("/prompts/sync").json()["registered"]
    rows = c.get("/prompts").json()
    assert {r["name"] for r in rows} >= {"arena.agent.v0", "arena.judge.system"}


def test_cli_sync_and_list(tree, capsys):
    p = __import__("argparse").ArgumentParser()
    sub = p.add_subparsers()
    prompts_cmd.register(sub)
    args = p.parse_args(["prompts", "sync"])
    assert args.handler(args) == 0
    args = p.parse_args(["prompts", "list", "--json"])
    capsys.readouterr()
    assert args.handler(args) == 0
    assert "arena.judge.system" in capsys.readouterr().out


DASH = Path(__file__).resolve().parents[2] / "dashboard"
sys.path.insert(0, str(DASH))
_spec = importlib.util.spec_from_file_location("dashboard_api", DASH / "api.py")
api_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(api_mod)


def _page(monkeypatch, handler) -> AppTest:
    fake = api_mod.ArenaAPI(base_url="http://x", transport=httpx.MockTransport(handler))
    monkeypatch.setattr(api_mod, "get_api", lambda: fake)
    sys.modules["api"] = api_mod
    at = AppTest.from_file(str(DASH / "pages" / "Prompts.py"), default_timeout=15)
    at.run()
    return at


def test_page_lists_prompts(monkeypatch):
    rows = [{"name": "arena.judge.system", "version": 2, "sha256": "a" * 64, "kind": "judge", "source_path": "p"}]
    at = _page(monkeypatch, lambda req: httpx.Response(200, json=rows))
    assert not at.exception
    df = at.table[0].value
    assert df.loc[0, "Prompt"] == "arena.judge.system" and df.loc[0, "Version"] == 2 and df.loc[0, "sha256"] == "a" * 12


def test_page_shows_error(monkeypatch):
    at = _page(monkeypatch, lambda req: httpx.Response(502, json={"error": {"code": "X", "message": "down"}}))
    assert not at.exception and "down" in at.error[0].value
