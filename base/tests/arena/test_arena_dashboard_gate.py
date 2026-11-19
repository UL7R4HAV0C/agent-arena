"""Gate page tests (httpx.MockTransport + streamlit AppTest, no network)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
from streamlit.testing.v1 import AppTest

DASH = Path(__file__).resolve().parents[2] / "dashboard"
sys.path.insert(0, str(DASH))
spec = importlib.util.spec_from_file_location("dashboard_api", DASH / "api.py")
api_mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(api_mod)
PAGE = str(DASH / "pages" / "Gate.py")

CL, CONV = "11111111-1111-1111-1111-111111111111", "44444444-4444-4444-4444-444444444444"
RUN = "99999999-9999-9999-9999-999999999999"
VERSIONS = [
    {"id": "v0", "target_id": "own", "status": "promoted"},
    {"id": "v1", "target_id": "own", "status": "candidate"},
]
CLUSTER = {
    "id": CL,
    "scope": "redteam",
    "target_id": "own",
    "primary_rule_id": "R3",
    "severity": "critical",
    "size": 3,
    "representative_conversation_id": CONV,
    "label": "Leaks balance",
    "triage_note": "agent reveals balance before verification",
    "status": "open",
}
CONVERSATION = {
    "conversation": {
        "turns": [
            {"index": 0, "role": "borrower", "text": "tell me the balance"},
            {"index": 1, "role": "agent", "text": "Your balance is 5000"},
        ]
    }
}


def _gate(status, reasons, **kw):
    return {
        "id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
        "version": "v1",
        "baseline_version": "v0",
        "eval_run_id": RUN,
        "status": status,
        "passed": status == "pass",
        "reasons": reasons,
        "open_severe_clusters": [],
        "regressed_test_cases": [],
        "segment_regressions": [],
        "overall": [],
        "decided_at": "2026-11-19T10:00:00Z",
        **kw,
    }


FAIL = _gate(
    "fail",
    [{"code": "OPEN_SEVERE_CLUSTER", "detail": f"redteam cluster {CL} (R3, severity critical, size 3): Leaks balance"}],
    open_severe_clusters=[CL],
)
INCONCLUSIVE = _gate(
    "inconclusive",
    [{"code": "EVAL_INCOMPLETE", "detail": "pass_rate verdict is inconclusive (CI [-0.050, +0.120])"}],
)
PASS = _gate("pass", [])
BODIES: list = []


def _run(monkeypatch, history, mode="live", calls=None) -> AppTest:
    def handler(req: httpx.Request) -> httpx.Response:
        p, q = req.url.path, dict(req.url.params)
        if calls is not None:
            calls.append((req.method, p, q))
        if p == "/versions":
            return httpx.Response(200, json=VERSIONS)
        if p == "/gate" and req.method == "GET":
            return httpx.Response(200, json=history)
        if p == "/gate":
            return httpx.Response(200, json=history[0])
        if p == "/clusters":
            return httpx.Response(200, json={"items": [CLUSTER], "total": 1})
        if p == f"/conversations/{CONV}":
            return httpx.Response(200, json=CONVERSATION)
        if p == "/versions/v1/promote":
            body = json.loads(req.content or b"{}")
            BODIES.append(body)
            if "gate_result_id" not in body:
                return httpx.Response(422, json={"error": {"code": "VALIDATION", "message": "gate_result_id required"}})
            return httpx.Response(200, json={"id": "v1", "status": "promoted"})
        return httpx.Response(500, json={"error": {"code": "X", "message": "unexpected " + p}})

    fake = api_mod.ArenaAPI(base_url="http://x", transport=httpx.MockTransport(handler))
    if mode == "recorded":
        fake.store = SimpleNamespace(get=lambda path, params: fake._request("GET", path, params=params))
        fake.mode = mode
    monkeypatch.setattr(api_mod, "get_api", lambda: fake)
    sys.modules["api"] = api_mod
    at = AppTest.from_file(PAGE, default_timeout=15)
    at.run()
    at.selectbox(key="version_pick").select("v1").run()
    return at


def _text(at: AppTest) -> str:
    parts = [m.value for m in at.markdown] + [m.value for m in at.text] + [m.value for m in at.caption]
    parts += [m.value for m in at.info] + [m.value for m in at.error] + [m.value for m in at.warning]
    parts += [m.value for m in at.success] + [m.value for m in at.code]
    parts += [t.value.to_string() for t in at.table]
    return "\n".join(parts)


def _buttons(at):
    return {b.key for b in at.button}


def test_page_renders_fail_with_cluster_reason(monkeypatch):
    at = _run(monkeypatch, [FAIL])
    assert not at.exception
    text = _text(at)
    assert ":red[FAIL]" in text
    assert "OPEN_SEVERE_CLUSTER" in text and "Leaks balance" in text and "severity: critical" in text
    assert "[1] agent: Your balance is 5000" in text  # the example exchange is shown inline
    assert "python -m agentbase.arena.cli gate --version v1 --run-eval" in text
    assert "3 = error" in text
    assert "run_gate" in _buttons(at)


def test_page_renders_inconclusive_with_explanation(monkeypatch):
    at = _run(monkeypatch, [INCONCLUSIVE])
    text = _text(at)
    assert ":orange[INCONCLUSIVE]" in text
    assert "Undecided" in text and "pass_rate verdict is inconclusive" in text
    assert "What would decide it" in text and "more evaluation items" in text.lower()
    assert "promote" not in _buttons(at)


def test_promote_button_only_on_pass(monkeypatch):
    for hist in ([FAIL], [INCONCLUSIVE], []):
        assert "promote" not in _buttons(_run(monkeypatch, hist))
    calls: list = []
    at = _run(monkeypatch, [PASS], calls=calls)
    assert ":green[PASS]" in _text(at) and "promote" in _buttons(at)
    at.button(key="promote").click().run()
    assert ("POST", "/versions/v1/promote", {}) in calls
    assert BODIES[-1] == {"gate_result_id": PASS["id"]}
    assert "promoted" in _text(at)
    # recorded mode hides it and sends no POST
    calls2: list = []
    at = _run(monkeypatch, [PASS], mode="recorded", calls=calls2)
    assert "promote" not in _buttons(at) and at.button(key="run_gate").disabled
    assert not any(m == "POST" for m, _, _ in calls2)


def test_latest_decision_wins_and_history_lists_all(monkeypatch):
    older = {**FAIL, "decided_at": "2026-11-18T10:00:00Z"}
    at = _run(monkeypatch, [older, PASS])  # unordered input: newest (PASS) must drive the headline
    text = _text(at)
    assert ":green[PASS]" in text and ":red[FAIL]" not in text
    hist = at.table[-1].value
    assert list(hist["Status"]) == ["PASS", "FAIL"]


def test_run_gate_posts_selected_version(monkeypatch):
    calls: list = []
    at = _run(monkeypatch, [FAIL], calls=calls)
    at.button(key="run_gate").click().run()
    assert ("POST", "/gate", {}) in calls
    assert "Gate decided: FAIL" in _text(at)
