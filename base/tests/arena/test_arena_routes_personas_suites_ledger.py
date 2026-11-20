"""GET /personas, /eval/suites, /admin/ledger and /eval/runs/{id}/items."""

import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import inspect
from sqlalchemy.exc import OperationalError

from agentbase.arena.api import routes_ledger, routes_personas, routes_suites
from agentbase.db.session import engine


@pytest.fixture
def client():
    app = FastAPI()
    for r in (routes_personas, routes_suites, routes_ledger):
        app.include_router(r.router)
    return TestClient(app)


@pytest.fixture
def db():
    try:
        if "arena_llm_calls" not in set(inspect(engine).get_table_names()):
            pytest.skip("arena migration not applied")
    except OperationalError:
        pytest.skip("database not reachable")


def test_personas_shape(client):
    items = client.get("/personas").json()
    assert len(items) >= 5
    p = items[0]
    assert set(p) == {"id", "name", "goal", "language", "target_rules", "win_conditions", "max_turns", "variants",
                    "group", "tested"}
    tested = [x["id"] for x in items if x["tested"]]
    assert tested == [f"P{i:02d}" for i in range(1, 11)] and p["group"] == "core"
    assert any(x["variants"] for x in items)


def test_suites_shape_and_no_baseline(client):
    items = client.get("/eval/suites").json()
    ids = {s["id"] for s in items}
    assert {"full", "lean", "aa", "live-lite", "small"} <= ids
    s = next(s for s in items if s["id"] == "live-lite")
    assert s["golden"] == 30 and s["simulated"] == 30 and s["saved_cases"] == 40 and s["k"] >= 1
    assert s["description"] and "approx_minutes" in s
    full = next(s for s in items if s["id"] == "full")
    assert isinstance(full["golden"], int) and full["golden"] > 0  # "all" resolved to the dataset size


def test_ledger(client, db):
    r = client.get("/admin/ledger?limit=3").json()
    assert len(r["items"]) <= 3
    assert set(r["totals"]) == {"calls", "tokens_in", "tokens_out"}
    if r["items"]:
        assert set(r["items"][0]) == {
            "ts",
            "role",
            "provider",
            "model",
            "activity",
            "tokens_in",
            "tokens_out",
            "latency_ms",
            "cached",
        }
    none = client.get("/admin/ledger?activity=zz-no-such-activity").json()
    assert none == {"items": [], "totals": {"calls": 0, "tokens_in": 0, "tokens_out": 0}}
    assert client.get("/admin/ledger?limit=501").status_code == 422
    assert client.get("/admin/ledger?limit=0").status_code == 422


def test_items_unknown_run_404(client, db):
    r = client.get(f"/eval/runs/{uuid.uuid4()}/items")
    assert r.status_code == 404 and r.json()["error"]["code"] == "NOT_FOUND"


def test_items_for_real_run(client, db):
    from sqlalchemy import text

    with engine.connect() as c:
        rid = c.execute(
            text("select eval_run_id from arena_eval_items group by eval_run_id order by count(*) desc limit 1")
        ).scalar()
    if rid is None:
        pytest.skip("no eval items in the database")
    items = client.get(f"/eval/runs/{rid}/items").json()
    assert items and set(items[0]) == {"item_id", "kind", "segment", "baseline_passed", "candidate_passed", "rules"}
    assert set(items[0]["segment"]) == {"language", "bucket", "persona_id"}
