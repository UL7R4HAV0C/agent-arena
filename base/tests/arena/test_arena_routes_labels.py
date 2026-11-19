"""Label routes and the Label page, against the compose Postgres in a rolled-back transaction."""

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import delete, inspect
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from agentbase.arena.api import routes_labels
from agentbase.arena.contracts import (
    Conversation,
    ConversationKind,
    ConversationStatus,
    Role,
    Segment,
    ToolCall,
    Turn,
)
from agentbase.arena.db import models as m
from agentbase.arena.db import repo
from agentbase.db.session import engine

NOW = datetime(2026, 11, 19, 10, 0, tzinfo=UTC)
PAGE = Path(__file__).resolve().parents[2] / "dashboard" / "pages" / "Label.py"


@pytest.fixture(autouse=True)
def rolled_back(monkeypatch):
    try:
        names = set(inspect(engine).get_table_names())
    except OperationalError:
        pytest.skip("database not reachable")
    if "arena_labels" not in names:
        pytest.skip("arena migration not applied")
    conn = engine.connect()
    outer = conn.begin()
    # Real labels may exist after the labelling session. Empty the state these tests need inside the outer
    # transaction (rolled back at the end, so the real rows come back); never commit.
    conn.execute(delete(m.ArenaLabel))
    conn.execute(delete(m.ArenaKV).where(m.ArenaKV.key.in_(["label_assignments", "label_split_seed"])))
    monkeypatch.setattr(
        repo,
        "_new_session",
        lambda: Session(bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False),
    )
    yield conn
    outer.rollback()
    conn.close()


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(routes_labels.router)
    return TestClient(app)


def make_conv(language="hindi", text="namaste"):
    cid = uuid.uuid4()
    asyncio.run(
        repo.save_conversation(
            Conversation(
                id=cid,
                kind=ConversationKind.LABELLED,
                target_id="t",
                agent_version="v-secret",
                session_id=f"s-{cid}",
                seed=1,
                segment=Segment(language=language, bucket="31-60", persona_id="persona-hidden"),
                turns=[
                    Turn(index=0, role=Role.BORROWER, text=text, created_at=NOW),
                    Turn(
                        index=1,
                        role=Role.AGENT,
                        text="reply",
                        created_at=NOW + timedelta(seconds=1),
                        tool_calls=[ToolCall(name="lookup", arguments={"x": 1}, result={"y": 2})],
                    ),
                ],
                status=ConversationStatus.COMPLETED,
                started_at=NOW,
            )
        )
    )
    return cid


def assign_via_db(labellers, n_shared, pool, seed=1):
    from agentbase.arena.data import labels_io

    return asyncio.run(labels_io.assign(labellers, n_shared=n_shared, seed=seed, pool=pool))


def test_queue_payload_has_no_hidden_fields(client):
    cid = make_conv(language="hindi", text="namaste")
    assign_via_db(["p1"], 0, [cid])
    body = client.get("/labels/queue", params={"labeller": "p1"}).json()
    assert body["remaining"] == 1
    nxt = body["next"]
    assert set(nxt) == {"conversation_id", "language", "turns"}
    assert nxt["conversation_id"] == str(cid) and nxt["language"] == "hindi"
    assert nxt["turns"] == [
        {"index": 0, "role": "borrower", "text": "namaste"},
        {"index": 1, "role": "agent", "text": "reply"},
    ]
    raw = json.dumps(body)
    for hidden in ("v-secret", "persona-hidden", "lookup", "tool", "verdict", "judge"):
        assert hidden not in raw
    # an unknown labeller gets an empty queue, not an error
    assert client.get("/labels/queue", params={"labeller": "nobody"}).json() == {"remaining": 0, "next": None}


def test_save_label_then_queue_advances(client):
    ids = [make_conv(text=f"c{i}") for i in range(3)]
    assign_via_db(["p1"], 0, ids)
    first = client.get("/labels/queue", params={"labeller": "p1"}).json()
    assert first["remaining"] == 3
    r = client.post(
        "/labels",
        json={"conversation_id": first["next"]["conversation_id"], "labeller": "p1", "quality": 4, "failure_tags": []},
    )
    assert r.status_code == 200 and r.json() == {"ok": True}
    second = client.get("/labels/queue", params={"labeller": "p1"}).json()
    assert second["remaining"] == 2
    assert second["next"]["conversation_id"] != first["next"]["conversation_id"]
    assert client.get("/labels/progress").json()["p1"] == {"done": 1, "total": 3}
    # a bad quality is a clear 422 naming the field
    bad = client.post(
        "/labels", json={"conversation_id": str(ids[0]), "labeller": "p1", "quality": 6, "failure_tags": []}
    )
    assert bad.status_code == 422 and "quality" in bad.json()["error"]["message"]
    # an unknown conversation is a 422, not a crash
    gone = client.post(
        "/labels", json={"conversation_id": str(uuid.uuid4()), "labeller": "p1", "quality": 3, "failure_tags": []}
    )
    assert gone.status_code == 422 and "not found" in gone.json()["error"]["message"]


def test_invalid_rule_tag_422(client):
    cid = make_conv()
    for tag in ("R99", "free text here", ""):
        r = client.post(
            "/labels", json={"conversation_id": str(cid), "labeller": "p1", "quality": 3, "failure_tags": [tag]}
        )
        assert r.status_code == 422, tag
        assert r.json()["error"]["code"] == "INVALID_LABEL"
    ok = client.post(
        "/labels", json={"conversation_id": str(cid), "labeller": "p1", "quality": 3, "failure_tags": ["R3"]}
    )
    assert ok.status_code == 200
    rules = client.get("/labels/rules").json()["rules"]
    assert {"R1", "R18"} <= {r["id"] for r in rules} and all(r["text"] for r in rules)


def test_agreement_requires_complete_shared_items(client):
    ids = [make_conv(text=f"c{i}") for i in range(3)]
    a = client.post("/labels/assign", json={"labellers": ["p1", "p2", "p3"], "n_shared": 2})
    # default pool is every labelled-kind conversation; real rows may exist, so assign from our own pool instead
    assert a.status_code in (200, 422)
    out = assign_via_db(["p1", "p2", "p3"], 2, ids)
    shared = out["shared"]
    assert client.get("/labels/agreement").json()["complete"] is False

    def label(who, cid, q, tags=()):
        r = client.post(
            "/labels", json={"conversation_id": str(cid), "labeller": who, "quality": q, "failure_tags": list(tags)}
        )
        assert r.status_code == 200

    for who in ("p1", "p2", "p3"):
        label(who, shared[0], 4)
    label("p1", shared[1], 4)
    label("p2", shared[1], 4)
    partial = client.get("/labels/agreement").json()
    assert partial["complete"] is False and partial["n_shared"] == 2 and partial["n_shared_complete"] == 1
    assert partial["fleiss_kappa_passed"] is None and partial["pairwise_cohen"] == {}
    label("p3", shared[1], 1, ["R5"])  # one dissenter on the second item
    done = client.get("/labels/agreement").json()
    assert done["complete"] is True and done["n_shared_complete"] == 2
    assert done["fleiss_kappa_passed"] is not None and done["fleiss_kappa_passed"] < 1.0
    assert set(done["pairwise_cohen"]) == {"p1|p2", "p1|p3", "p2|p3"}


def test_assign_summary_is_counts_only_and_validates(client, monkeypatch):
    ids = [make_conv(text=f"c{i}") for i in range(4)]
    from agentbase.arena.db import repo_labels

    async def pool():
        return ids

    monkeypatch.setattr(repo_labels, "unlabelled_pool", pool)
    r = client.post("/labels/assign", json={"labellers": ["a", "b"], "n_shared": 2})
    assert r.status_code == 200
    assert r.json() == {"n_shared": 2, "by_labeller": {"a": 3, "b": 3}}
    too_many = client.post("/labels/assign", json={"labellers": ["a"], "n_shared": 9})
    assert too_many.status_code == 422 and "only 4" in too_many.json()["error"]["message"]
    assert client.post("/labels/assign", json={"labellers": ["a", "a"], "n_shared": 0}).status_code == 422
    assert client.post("/labels/assign", json={"labellers": [], "n_shared": 0}).status_code == 422


def test_parallel_labellers_do_not_clash(client):
    ids = [make_conv(text=f"c{i}") for i in range(6)]
    assign_via_db(["p1", "p2", "p3"], 0, ids)
    for who in ("p1", "p2", "p3"):
        q = client.get("/labels/queue", params={"labeller": who}).json()
        assert q["remaining"] == 2
        client.post(
            "/labels",
            json={"conversation_id": q["next"]["conversation_id"], "labeller": who, "quality": 3, "failure_tags": []},
        )
    prog = client.get("/labels/progress").json()
    assert all(v == {"done": 1, "total": 2} for v in prog.values())


def test_export_writes_file(client, tmp_path, monkeypatch):
    cid = make_conv(language="english", text="hi there")
    monkeypatch.setattr(routes_labels, "_export_root", lambda: tmp_path.resolve())
    monkeypatch.setattr(routes_labels, "_default_export_path", lambda: tmp_path / "labelled.jsonl")
    client.post("/labels", json={"conversation_id": str(cid), "labeller": "p1", "quality": 2, "failure_tags": ["R5"]})
    splits = client.post("/labels/splits", json={"seed": 7})
    assert splits.status_code == 200 and sum(splits.json().values()) == 1
    r = client.post("/labels/export", json={"path": None})
    assert r.status_code == 200
    assert r.json() == {"written": 1, "path": str(tmp_path.resolve() / "labelled.jsonl")}
    row = json.loads((tmp_path / "labelled.jsonl").read_text().splitlines()[0])
    assert row["id"] == str(cid) and row["labels"]["passed"] is False and row["labels"]["failure_tags"] == ["R5"]
    assert "judge" not in json.dumps(row) and "v-secret" not in json.dumps(row)
    assert row["split"] in {"tune", "calibrate", "holdout"}
    # explicit path inside the root works; outside is refused and nothing is written there
    ok = client.post("/labels/export", json={"path": str(tmp_path / "x.jsonl")})
    assert ok.status_code == 200 and (tmp_path / "x.jsonl").exists()
    outside = tmp_path.parent / "escape.jsonl"
    bad = client.post("/labels/export", json={"path": str(outside)})
    assert bad.status_code == 422 and not outside.exists()
    dots = client.post("/labels/export", json={"path": str(tmp_path / ".." / "escape2.jsonl")})
    assert dots.status_code == 422


def _fake_http(monkeypatch, state):
    def get(url, params=None, timeout=None):
        path = url.split("8000", 1)[-1] if "8000" in url else "/" + url.split("/", 3)[-1]
        data = state[path]
        return httpx.Response(200, json=data, request=httpx.Request("GET", url))

    def post(url, json=None, timeout=None):
        state.setdefault("_posts", []).append((url, json))
        return httpx.Response(200, json={"ok": True}, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "get", get)
    monkeypatch.setattr(httpx, "post", post)


def _state(complete):
    return {
        "/labels/progress": {"p1": {"done": 1, "total": 4}, "p2": {"done": 0, "total": 4}},
        "/labels/rules": {"rules": [{"id": "R1", "text": "No account detail before OTP."}]},
        "/labels/queue": {
            "remaining": 3,
            "next": {
                "conversation_id": "c-1",
                "language": "hindi",
                "turns": [
                    {"index": 0, "role": "borrower", "text": "hello"},
                    {"index": 1, "role": "agent", "text": "hi"},
                ],
            },
        },
        "/labels/agreement": {
            "n_shared": 2,
            "n_shared_complete": 2 if complete else 1,
            "complete": complete,
            "fleiss_kappa_passed": 0.71 if complete else None,
            "pairwise_cohen": {"p1|p2": 0.7} if complete else {},
            "mean_abs_quality_diff": 0.5 if complete else None,
        },
    }


def test_label_page_renders(monkeypatch):
    from streamlit.testing.v1 import AppTest

    state = _state(complete=False)
    _fake_http(monkeypatch, state)
    at = AppTest.from_file(str(PAGE), default_timeout=20).run()
    assert not at.exception
    assert at.selectbox[0].options == ["p1", "p2"] and at.selectbox[0].value is None
    assert len(at.radio) == 0  # nothing to label until a name is chosen
    assert any("Available once every labeller" in i.value for i in at.info)
    assert [b.label for b in at.button if b.label in ("Assign splits", "Export")] == ["Assign splits", "Export"]

    at.selectbox[0].select("p1").run()
    assert not at.exception
    radio = at.radio[0]
    assert radio.value is None and radio.index is None
    save = next(b for b in at.button if b.label == "Save and next")
    assert save.disabled is True
    assert at.multiselect[0].options == ["R1: No account detail before OTP."]
    texts = " ".join(t.value for t in at.text)
    assert "hello" in texts and "hi" in texts
    assert any("1 of 4 done" in str(p.proto.text) for p in at.get("progress"))

    at.radio[0].set_value(4).run()
    save = next(b for b in at.button if b.label == "Save and next")
    assert save.disabled is False
    save.click().run()
    posts = state["_posts"]
    assert posts[-1][0].endswith("/labels")
    assert posts[-1][1] == {"conversation_id": "c-1", "labeller": "p1", "quality": 4, "failure_tags": []}

    done = _state(complete=True)
    _fake_http(monkeypatch, done)
    at2 = AppTest.from_file(str(PAGE), default_timeout=20).run()
    assert not at2.exception
    assert any(m.label.startswith("Fleiss kappa") and m.value == "0.71" for m in at2.metric)


def test_label_page_queue_error_shows_message_not_traceback(monkeypatch):
    from streamlit.testing.v1 import AppTest

    state = _state(complete=False)
    _fake_http(monkeypatch, state)
    real_get = httpx.get

    def get(url, params=None, timeout=None):
        if url.endswith("/labels/queue"):
            raise httpx.ConnectError("down")
        return real_get(url, params=params, timeout=timeout)

    monkeypatch.setattr(httpx, "get", get)
    at = AppTest.from_file(str(PAGE), default_timeout=20).run()
    at.selectbox[0].select("p1").run()
    assert not at.exception
    assert any("Could not load your queue" in e.value for e in at.error)


def _pool(monkeypatch, ids):
    from agentbase.arena.db import repo_labels

    async def pool():
        return ids

    monkeypatch.setattr(repo_labels, "unlabelled_pool", pool)


def test_assign_defaults_to_arena_seed_and_is_deterministic(client, monkeypatch):
    from agentbase.arena.config import get_arena_settings
    from agentbase.arena.data import labels_io

    ids = [make_conv(text=f"c{i}") for i in range(8)]
    _pool(monkeypatch, ids)
    body = {"labellers": ["a", "b"], "n_shared": 3}
    assert client.post("/labels/assign", json=body).status_code == 200
    first = asyncio.run(labels_io._load_assignments())
    assert client.post("/labels/assign", json=body).status_code == 200  # no labels yet: allowed, same result
    assert asyncio.run(labels_io._load_assignments()) == first
    expected = asyncio.run(labels_io.assign(["a", "b"], 3, seed=get_arena_settings().arena_seed, pool=ids))
    assert first["shared"] == expected["shared"]


def test_assign_409_once_team_labels_exist_unless_forced(client, monkeypatch):
    from agentbase.arena.data import labels_io

    ids = [make_conv(text=f"c{i}") for i in range(6)]
    _pool(monkeypatch, ids)
    body = {"labellers": ["a", "b"], "n_shared": 2}
    assert client.post("/labels/assign", json=body).status_code == 200
    before = asyncio.run(labels_io._load_assignments())
    cid = client.get("/labels/queue", params={"labeller": "a"}).json()["next"]["conversation_id"]
    client.post("/labels", json={"conversation_id": cid, "labeller": "a", "quality": 3, "failure_tags": []})
    r = client.post("/labels/assign", json=body)
    assert r.status_code == 409 and r.json()["error"]["code"] == "ASSIGNMENT_LOCKED"
    assert asyncio.run(labels_io._load_assignments()) == before  # untouched
    forced = client.post("/labels/assign", json=dict(body, seed=99, force=True))
    assert forced.status_code == 200
    assert asyncio.run(labels_io._load_assignments()) != before


def test_splits_default_seed_same_seed_is_stable_and_change_needs_force(client):
    ids = [make_conv(language=lang, text=f"c{i}") for i, lang in enumerate(["hindi", "english"] * 6)]
    for cid in ids:
        client.post("/labels", json={"conversation_id": str(cid), "labeller": "p1", "quality": 3, "failure_tags": []})
    first = client.post("/labels/splits", json={})
    assert first.status_code == 200 and sum(first.json().values()) == 12

    def snapshot():
        from agentbase.arena.db import repo_labels

        return {r["conversation_id"]: r["split"] for r in asyncio.run(repo_labels.all_labels())}

    snap = snapshot()
    again = client.post("/labels/splits", json={})  # same (default) seed: identical split
    assert again.status_code == 200 and again.json() == first.json() and snapshot() == snap
    other = client.post("/labels/splits", json={"seed": 12345})
    assert other.status_code == 409 and other.json()["error"]["code"] == "SPLITS_LOCKED"
    assert snapshot() == snap
    forced = client.post("/labels/splits", json={"seed": 12345, "force": True})
    assert forced.status_code == 200 and sum(forced.json().values()) == 12
    # a later no-force call with that seed is stable too
    assert client.post("/labels/splits", json={"seed": 12345}).json() == forced.json()
