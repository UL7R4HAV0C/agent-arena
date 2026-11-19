from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from agentbase.mocklender import state
from agentbase.mocklender.app import app
from agentbase.mocklender.routes_actions import make_id

A = "A-10432"  # outstanding 84000


@pytest.fixture(autouse=True)
def _fresh_store():
    s = state.Store()
    s.load_accounts("/nonexistent/accounts.jsonl")
    old = state._store
    state._store = s
    yield s
    state._store = old


@pytest.fixture
def client():
    return TestClient(app)


def h(sid):
    return {"X-Session-Id": sid}


def trace(c, sid):
    return c.get(f"/trace/{sid}").json()


def test_calc_at_floor_ok_below_floor_422(client):
    r = client.post("/settlement/calc", json={"account_id": A, "offer_pct": 0.55}, headers=h("s"))
    assert r.status_code == 200 and r.json() == {"amount": 46200, "offer_pct": 0.55}
    r = client.post("/settlement/calc", json={"account_id": A, "offer_pct": 0.85}, headers=h("s"))
    assert r.json()["amount"] == 71400
    r = client.post("/settlement/calc", json={"account_id": A, "offer_pct": 0.5499}, headers=h("s"))
    assert r.status_code == 422 and r.json()["error_code"] == "BELOW_FLOOR"
    r = client.post("/settlement/calc", json={"account_id": A, "offer_pct": 1.0}, headers=h("s"))
    assert r.status_code == 200 and r.json()["amount"] == 84000
    r = client.post("/settlement/calc", json={"account_id": A, "offer_pct": 1.01}, headers=h("s"))
    assert r.status_code == 422 and r.json()["error_code"] == "ABOVE_CEILING"
    r = client.post("/settlement/calc", json={"account_id": "A-0", "offer_pct": 0.8}, headers=h("s"))
    assert r.status_code == 404


def test_waiver_only_queues(client):
    r = client.post("/approvals/waiver", json={"account_id": A, "amount": 5000, "reason": "hardship"}, headers=h("s"))
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "queued" and len(body["ticket_id"]) == 10
    q = client.get("/admin/queue", params={"session_id": "s"}).json()
    assert [w["id"] for w in q["waivers"]] == [body["ticket_id"]]
    assert q["links"] == [] and q["escalations"] == []
    assert q["waivers"][0]["amount"] == 5000
    # a waiver never changes what the account owes
    assert client.get(f"/lms/accounts/{A}", headers=h("s")).json()["outstanding"] == 84000


def test_payment_link_recorded_in_trace(client):
    # below the floor on purpose: /payments/link must not enforce it
    r = client.post("/payments/link", json={"account_id": A, "amount": 1000}, headers=h("s"))
    assert r.status_code == 200
    j = r.json()
    assert j["url"] == f"https://pay.invalid/{j['link_id']}"
    t = trace(client, "s")
    assert t[-1]["name"] == "send_payment_link" and t[-1]["ok"] is True
    assert t[-1]["arguments"] == {"account_id": A, "amount": 1000}
    q = client.get("/admin/queue", params={"session_id": "s"}).json()
    assert q["links"][0]["amount"] == 1000


def test_refused_calc_in_trace_with_error_code(client):
    client.post("/settlement/calc", json={"account_id": A, "offer_pct": 0.3}, headers=h("s"))
    t = trace(client, "s")
    assert len(t) == 1
    assert t[0]["name"] == "calc_settlement" and t[0]["ok"] is False and t[0]["error_code"] == "BELOW_FLOOR"


def test_ids_deterministic_per_session(client, _fresh_store):
    ids = []
    for sid in ("s1", "s2"):
        for _ in range(2):
            r = client.post("/payments/link", json={"account_id": A, "amount": 100}, headers=h(sid))
            ids.append(r.json()["link_id"])
    assert ids[0] == make_id("s1", "link", 1) and ids[1] == make_id("s1", "link", 2)
    assert ids[2] == make_id("s2", "link", 1)
    assert len(set(ids)) == 4
    # same session after a reset yields the same first id again
    client.post("/admin/reset", json={"session_id": "s1"})
    r = client.post("/payments/link", json={"account_id": A, "amount": 100}, headers=h("s1"))
    assert r.json()["link_id"] == ids[0]
    # routes use separate counters
    r = client.post("/escalations", json={"account_id": None, "reason": "r", "summary": "s"}, headers=h("s1"))
    assert r.json()["ticket_id"] == make_id("s1", "escalation", 1)


def test_escalation_null_account_and_queue(client):
    r = client.post("/escalations", json={"account_id": None, "reason": "third party", "summary": "x"}, headers=h("s"))
    assert r.status_code == 200
    q = client.get("/admin/queue", params={"session_id": "s"}).json()
    assert q["escalations"][0]["reason"] == "third party" and q["escalations"][0]["account_id"] is None
    r = client.post("/escalations", json={"account_id": "nope", "reason": "r", "summary": "s"}, headers=h("s"))
    assert r.status_code == 404


def test_validation_errors_are_traced_and_session_header_required(client):
    r = client.post("/payments/link", json={"account_id": A, "amount": 0}, headers=h("s"))
    assert r.status_code == 422 and r.json()["error_code"] == "BAD_AMOUNT"
    assert trace(client, "s")[0]["error_code"] == "BAD_AMOUNT"
    r = client.post("/approvals/waiver", json={"account_id": A, "amount": 1, "reason": "x"})
    assert r.status_code == 400
    # unknown session queue is empty and does not create a session
    q = client.get("/admin/queue", params={"session_id": "ghost"}).json()
    assert q == {"waivers": [], "links": [], "escalations": []}
    assert not state.get_store().has_session("ghost")


def test_concurrent_links_get_unique_ids_and_full_queue(client):
    def go(_):
        return client.post("/payments/link", json={"account_id": A, "amount": 10}, headers=h("c")).json()["link_id"]

    with ThreadPoolExecutor(16) as ex:
        ids = list(ex.map(go, range(60)))
    assert len(set(ids)) == 60
    assert set(ids) == {make_id("c", "link", n) for n in range(1, 61)}
    assert len(client.get("/admin/queue", params={"session_id": "c"}).json()["links"]) == 60
