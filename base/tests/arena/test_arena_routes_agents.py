"""Agent routes: list, read and create (paste a prompt).

Real agent_versions dir and real agents-service reload, real Postgres inside a transaction that rolls back.
Test agents are named zz-test-* and their directories are removed."""

import shutil
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import inspect
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from agentbase.arena.api import routes_agents
from agentbase.arena.config import get_arena_settings
from agentbase.arena.db import repo
from agentbase.db.session import engine

PROMPT = (
    "You are {{agent_name}} of {{lender_name}}. Offer {{my_custom_var}} politely. "
    "Today is {{ sarvam_variables.current_date }}."
)


@pytest.fixture(autouse=True)
def rolled_back(monkeypatch):
    try:
        names = set(inspect(engine).get_table_names())
    except OperationalError:
        pytest.skip("database not reachable")
    if "arena_agent_versions" not in names:
        pytest.skip("arena migration not applied")
    conn = engine.connect()
    outer = conn.begin()
    monkeypatch.setattr(
        repo,
        "_new_session",
        lambda: Session(bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False),
    )
    yield
    outer.rollback()
    conn.close()


@pytest.fixture
def root():
    # the arena settings fixture clears env, so ask the same default the service uses
    return Path(get_arena_settings().arena_agent_versions_dir)


@pytest.fixture
def created(root):
    ids: list[str] = []
    yield ids
    for i in ids:
        shutil.rmtree(root / i, ignore_errors=True)


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(routes_agents.router)
    return TestClient(app)


def test_list_and_get_existing(client, root):
    if not (root / "v0" / "system_prompt.md").is_file():
        pytest.skip("no v0 version directory")
    items = client.get("/agents").json()
    ids = [a["id"] for a in items]
    assert "v0" in ids and len(ids) == len(set(ids))
    a = next(a for a in items if a["id"] == "v0")
    assert a["has_prompt"] is True and a["words"] > 0 and isinstance(a["tools"], list)
    d = client.get("/agents/v0").json()
    assert d["system_prompt"].strip() and d["config_hash"] and "meta" in d and "tool_policy" in d
    assert isinstance(d["change_log"], list)


def test_get_unknown_is_404_with_error_body(client):
    r = client.get("/agents/does-not-exist-xyz")
    assert r.status_code == 404 and r.json()["error"]["code"] == "NOT_FOUND"
    assert client.get("/agents/..%2Fetc").status_code == 404


def test_create_agent_roundtrip(client, root, created):
    aid = "zz-test-paste-1"
    created.append(aid)
    r = client.post("/agents", json={"id": aid, "system_prompt": PROMPT, "label": "pasted by test"})
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["id"] == aid and d["origin"] == "manual" and d["status"] == "candidate"
    assert d["template_vars"] == ["agent_name", "lender_name", "my_custom_var", "sarvam_variables.current_date"]
    assert len(d["tools"]) == 7 and "end_interaction" in d["tools"]
    assert d["meta"]["passthrough_vars"] == ["my_custom_var"]
    assert d["meta"]["fallback_reply"] and d["meta"]["refusal_reply"] and d["meta"]["verification"] == "otp"
    assert d["change_log"] == [{"rule_id": "", "change": "pasted by test"}]
    assert all(not t_rule for t_rule in [d["tool_policy"]["tools"]["verify_borrower"]["requires_verified"]])
    assert (root / aid / "system_prompt.md").is_file()

    listed = [a["id"] for a in client.get("/agents").json()]
    assert listed.count(aid) == 1
    assert client.get(f"/agents/{aid}").json()["config_hash"] == d["config_hash"]
    assert client.post("/agents", json={"id": aid, "system_prompt": "x"}).status_code == 409


def test_unknown_vars_render_without_crash(client, root, created):
    """Rendering as the agents service does (StrictUndefined) must not fail for a pasted {{custom}} variable."""
    from agentbase.agents_svc.render import render_context
    from agentbase.arena.prompts import PromptLoader

    aid = "zz-test-paste-2"
    created.append(aid)
    assert client.post("/agents", json={"id": aid, "system_prompt": PROMPT}).status_code == 201
    import yaml

    meta = yaml.safe_load((root / aid / "meta.yaml").read_text())
    text = PromptLoader(root=root).render(f"{aid}/system_prompt.md", **render_context({}, meta)).text
    assert "{{my_custom_var}}" in text and "Asha" in text


def test_create_from_parent_copies_defaults(client, root, created):
    if not (root / "bb-v0" / "system_prompt.md").is_file():
        pytest.skip("no bb-v0")
    aid = "zz-test-paste-3"
    created.append(aid)
    r = client.post(
        "/agents",
        json={
            "id": aid,
            "system_prompt": "Be brief.",
            "parent_id": "bb-v0",
            "tools": ["get_account"],
            "verification": "otp",
        },
    )
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["parent_id"] == "bb-v0" and d["tools"] == ["get_account"] and d["verification"] == "otp"
    assert d["meta"]["fallback_reply"] == "I am connecting you to a colleague."


@pytest.mark.parametrize(
    "body,code",
    [
        ({"id": "bad id!", "system_prompt": "x"}, "INVALID_ID"),
        ({"id": "zz-test-x", "system_prompt": "   "}, "INVALID_PROMPT"),
        ({"id": "zz-test-x", "system_prompt": "{% if a %}x{% endif %}"}, "INVALID_PROMPT"),
        ({"id": "zz-test-x", "system_prompt": "{{ unclosed"}, "INVALID_PROMPT"),
        ({"id": "zz-test-x", "system_prompt": "ok", "tools": ["rm_rf"]}, "INVALID_TOOLS"),
        ({"id": "zz-test-x", "system_prompt": "ok", "parent_id": "nope-nope"}, "NOT_FOUND"),
    ],
)
def test_create_rejects_bad_input(client, root, body, code):
    r = client.post("/agents", json=body)
    assert r.status_code in (404, 422) and r.json()["error"]["code"] == code
    assert not (root / "zz-test-x").exists()
