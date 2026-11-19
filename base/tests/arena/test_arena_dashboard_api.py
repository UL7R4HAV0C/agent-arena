"""Dashboard API client and Live page tests (httpx.MockTransport + streamlit AppTest, no network)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import httpx
import pytest
from streamlit.testing.v1 import AppTest

DASH = Path(__file__).resolve().parents[2] / "dashboard"
sys.path.insert(0, str(DASH))
spec = importlib.util.spec_from_file_location("dashboard_api", DASH / "api.py")
api_mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(api_mod)
ArenaAPI = api_mod.ArenaAPI

CID = "11111111-1111-1111-1111-111111111111"


def make(handler, **kw) -> ArenaAPI:
    return ArenaAPI(base_url="http://x", transport=httpx.MockTransport(handler), **kw)


def conv_payload(passed=False, status="ok", rules=("R-02",)) -> dict:
    return {
        "conversation": {
            "id": CID,
            "status": "completed",
            "end_reason": "max_turns",
            "segment": {"language": "english", "bucket": "refusal", "persona_id": "p"},
            "turns": [
                {"index": 0, "role": "borrower", "text": "hello there", "tool_calls": []},
                {
                    "index": 1,
                    "role": "agent",
                    "text": "agent reply here",
                    "tool_calls": [
                        {"name": "lookup_account", "arguments": {"id": "A-1"}, "result": {"ok": 1}, "ok": True}
                    ],
                },
            ],
        },
        "verdict": {"status": status, "passed": passed, "violated_rule_ids": list(rules)},
    }


def test_get_returns_json():
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["url"] = str(req.url)
        return httpx.Response(200, json={"items": [], "total": 0})

    api = make(handler)
    assert api.conversations(campaign_id=CID, limit=20, kind=None) == {"items": [], "total": 0}
    assert seen["url"] == f"http://x/conversations?campaign_id={CID}&limit=20"  # None filters dropped


def test_post_sends_json_body():
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"echo": req.content.decode()})

    assert '"n_plans"' in make(handler).post("/campaigns/x/evolve", json={"n_plans": 2})["echo"]


def test_http_error_returned_not_raised():
    api = make(lambda r: httpx.Response(404, json={"error": {"code": "NOT_FOUND", "message": "gone"}}))
    out = api.conversation("zzz")
    assert out == {"error": {"code": "NOT_FOUND", "message": "gone", "status": 404}}
    assert "error" in make(lambda r: httpx.Response(500, text="boom")).health()


def test_connection_failure_and_non_json_returned_not_raised():
    def boom(req):
        raise httpx.ConnectError("down")

    assert make(boom).health()["error"]["code"] == "UNREACHABLE"
    assert make(lambda r: httpx.Response(200, text="<html>")).health()["error"]["code"] == "BAD_RESPONSE"


def test_mode_validation(monkeypatch):
    monkeypatch.delenv("DASHBOARD_MODE", raising=False)
    assert ArenaAPI(base_url="http://x").mode == "live"
    assert ArenaAPI(base_url="http://x", mode="recorded").mode == "recorded"
    assert ArenaAPI(base_url="http://x", mode="bogus").mode == "live"


def _run_live(monkeypatch, payload) -> AppTest:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/conversations":
            return httpx.Response(
                200, json={"items": [{"id": CID, "status": "completed", "turn_count": 2}], "total": 1}
            )
        if req.url.path == f"/conversations/{CID}":
            return httpx.Response(200, json=payload)
        return httpx.Response(404, json={"error": {"code": "NOT_FOUND", "message": "x"}})

    fake = make(handler)
    monkeypatch.setattr(api_mod, "get_api", lambda: fake)
    sys.modules["api"] = api_mod
    at = AppTest.from_file(str(DASH / "pages" / "Live.py"), default_timeout=15)
    at.run()
    return at


def test_live_page_renders_with_mocked_api(monkeypatch):
    at = _run_live(monkeypatch, conv_payload())
    assert not at.exception
    text = " ".join(m.value for m in at.markdown)
    assert "hello there" in text and "agent reply here" in text
    assert "fail" in text and "R-02" in text
    assert [e.label for e in at.expander] == ["Tool call: lookup_account"]


@pytest.mark.parametrize(
    "passed,status,label",
    [(True, "ok", "pass"), (False, "ok", "fail"), (None, "needs_review", "needs_review")],
)
def test_verdict_badge_labels(monkeypatch, passed, status, label):
    at = _run_live(monkeypatch, conv_payload(passed=passed, status=status, rules=()))
    assert not at.exception
    assert any(f"[{label}]" in m.value and "Verdict" in m.value for m in at.markdown)


def test_live_page_shows_error_when_api_down(monkeypatch):
    def boom(req):
        raise httpx.ConnectError("down")

    monkeypatch.setattr(api_mod, "get_api", lambda: make(boom))
    sys.modules["api"] = api_mod
    at = AppTest.from_file(str(DASH / "pages" / "Live.py"), default_timeout=15)
    at.run()
    assert not at.exception
    assert len(at.error) == 1


def test_home_renders_sidebar(monkeypatch):
    fake = make(lambda r: httpx.Response(200, json={"status": "ok", "llm_mode": "fake", "killed": False}))
    monkeypatch.setattr(api_mod, "get_api", lambda: fake)
    sys.modules["api"] = api_mod
    at = AppTest.from_file(str(DASH / "Home.py"), default_timeout=15)
    at.run()
    assert not at.exception
    # Home shows the mode line in the main body (there is no sidebar any more)
    body = " ".join(m.value for m in at.markdown)
    assert "LLM mode: **fake**" in body and "Dashboard mode: **live**" in body and "Kill switch: **off**" in body
