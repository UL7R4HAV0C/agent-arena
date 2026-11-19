"""Home status page tests (httpx.MockTransport + streamlit AppTest, no network)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import httpx
from streamlit.testing.v1 import AppTest

DASH = Path(__file__).resolve().parents[2] / "dashboard"
sys.path.insert(0, str(DASH))
spec = importlib.util.spec_from_file_location("dashboard_api", DASH / "api.py")
api_mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(api_mod)
PAGE = str(DASH / "Home.py")

HEALTH = {
    "status": "ok",
    "llm_mode": "fake",
    "killed": False,
    "services": {"mock-lender": "ok", "agents": False},
}
STATUS = {"killed": False, "budget_calls_per_hour": 4000, "llm_mode": "fake"}
NOT_FOUND = {"error": {"code": "NOT_FOUND", "message": "none"}}


def _run(monkeypatch, routes: dict, mode="live", calls: list | None = None) -> AppTest:
    def handler(req: httpx.Request) -> httpx.Response:
        if calls is not None:
            calls.append((req.method, req.url.path))
        hit = routes.get((req.method, req.url.path))
        if hit is None:
            return httpx.Response(404, json=NOT_FOUND)
        return httpx.Response(200, json=hit)

    fake = api_mod.ArenaAPI(base_url="http://x", mode=mode, transport=httpx.MockTransport(handler))
    monkeypatch.setattr(api_mod, "get_api", lambda: fake)
    sys.modules["api"] = api_mod
    at = AppTest.from_file(PAGE, default_timeout=15)
    at.run()
    return at


def _text(at: AppTest) -> str:
    parts = [m.value for m in at.markdown] + [m.value for m in at.error] + [c.value for c in at.caption]
    parts += [f"{m.label}={m.value}" for m in at.metric] + [m.value for m in at.warning]
    return "\n".join(parts)


def _button(at: AppTest, key: str):
    return next(b for b in at.button if b.key == key)


def test_home_renders_with_summary(monkeypatch):
    routes = {
        ("GET", "/healthz"): HEALTH,
        ("GET", "/admin/status"): STATUS,
        ("GET", "/metrics/summary"): {
            "conversations_total": 180,
            "conversations_last_hour": 3,
            "verified_test_cases": 7,
            "open_severe_clusters": 1,
            "llm_calls_last_hour": 9,
            "targets": 2,
            "versions": 5,
        },
        ("GET", "/admin/budget"): {"calls": 0, "calls_last_hour": 1000},
    }
    at = _run(monkeypatch, routes)
    assert not at.exception
    metrics = {m.label: m.value for m in at.metric}
    assert metrics["arena"] == "OK" and metrics["mock-lender"] == "OK"
    assert metrics["agents"] == "DOWN" and metrics["mlflow"] == "UNKNOWN"
    assert metrics["targets"] == "2" and metrics["versions"] == "5" and metrics["conversations total"] == "180"
    assert metrics["verified test cases"] == "7" and metrics["open severe clusters"] == "1"
    text = _text(at)
    assert "LLM mode: **fake**" in text and "Dashboard mode: **live**" in text
    assert "1000 / 4000" in text and "25%" in text
    assert "Source: metrics summary" in text


def test_home_renders_when_metrics_route_missing(monkeypatch):
    routes = {
        ("GET", "/healthz"): {"status": "ok", "llm_mode": "fake", "killed": False},
        ("GET", "/targets"): [{"id": "a"}, {"id": "b"}, {"id": "c"}],
        ("GET", "/versions"): [{"id": "v1"}],
        ("GET", "/conversations"): {"items": [], "total": 42},
    }
    at = _run(monkeypatch, routes)  # /metrics/summary and /admin/budget both 404
    assert not at.exception
    metrics = {m.label: m.value for m in at.metric}
    assert metrics["targets"] == "3" and metrics["versions"] == "1" and metrics["conversations total"] == "42"
    assert metrics["mock-lender"] == "UNKNOWN" and metrics["agents"] == "UNKNOWN"
    text = _text(at)
    assert "Source: list endpoints" in text
    assert "LLM calls in the last hour: unknown" in text


def test_home_arena_unreachable_shows_error(monkeypatch):
    at = _run(monkeypatch, {})
    assert not at.exception
    assert any("Cannot reach the arena API" in e.value for e in at.error)
    assert {m.label: m.value for m in at.metric}["arena"] == "DOWN"
    assert "Kill switch: **unknown**" in _text(at)


def test_kill_requires_confirmation(monkeypatch):
    calls: list = []
    routes = {("GET", "/healthz"): HEALTH, ("POST", "/admin/kill"): {"killed": True}}
    at = _run(monkeypatch, routes, calls=calls)
    assert _button(at, "home_kill").disabled is True  # no confirmation yet
    assert ("POST", "/admin/kill") not in calls
    at.checkbox(key="home_kill_confirm").check().run()
    kill = _button(at, "home_kill")
    assert kill.disabled is False
    kill.click().run()
    assert ("POST", "/admin/kill") in calls
    assert calls.count(("POST", "/admin/kill")) == 1
    assert any("Kill switch ON" in w.value for w in at.warning)


def test_resume_calls_resume_when_killed(monkeypatch):
    calls: list = []
    routes = {
        ("GET", "/healthz"): HEALTH,
        ("GET", "/admin/status"): {**STATUS, "killed": True},
        ("POST", "/admin/resume"): {"killed": False},
    }
    at = _run(monkeypatch, routes, calls=calls)
    assert "Kill switch: **ON**" in _text(at)
    assert _button(at, "home_resume").disabled is False
    _button(at, "home_resume").click().run()
    assert ("POST", "/admin/resume") in calls
    assert any("cleared" in s.value for s in at.success)


def test_kill_disabled_in_recorded_mode(monkeypatch):
    calls: list = []
    at = _run(monkeypatch, {("GET", "/healthz"): HEALTH}, mode="recorded", calls=calls)
    assert not at.exception
    assert at.checkbox(key="home_kill_confirm").disabled is True
    assert _button(at, "home_kill").disabled is True
    assert _button(at, "home_resume").disabled is True
    assert all(m == "GET" for m, _ in calls)


def test_resume_enabled_when_not_killed_live(monkeypatch):
    at = _run(monkeypatch, {("GET", "/healthz"): HEALTH})  # killed False must not disable Resume
    assert _button(at, "home_resume").disabled is False


def test_kill_state_off_and_unknown_when_status_fails(monkeypatch):
    at = _run(monkeypatch, {("GET", "/healthz"): HEALTH, ("GET", "/admin/status"): STATUS})
    assert "Kill switch: **off**" in _text(at)
    at = _run(monkeypatch, {("GET", "/healthz"): HEALTH})  # /admin/status 404: degrade, no crash
    assert not at.exception
    assert "Kill switch: **unknown**" in _text(at)
    assert _button(at, "home_resume").disabled is False
