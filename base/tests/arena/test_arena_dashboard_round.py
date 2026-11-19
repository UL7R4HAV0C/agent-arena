"""Round page, readiness card, Wilson interval and recorded mode (httpx.MockTransport + AppTest, no network)."""

from __future__ import annotations

import ast
import importlib.util
import json
import math
import sys
from pathlib import Path

import httpx
from streamlit.testing.v1 import AppTest

from agentbase.arena.commands import record_demo

DASH = Path(__file__).resolve().parents[2] / "dashboard"
sys.path.insert(0, str(DASH))
spec = importlib.util.spec_from_file_location("dashboard_api_round", DASH / "api.py")
api_mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(api_mod)
recorded = record_demo.load_recorded()
ROUND_PAGE = str(DASH / "pages" / "Round.py")
GATE_PAGE = str(DASH / "pages" / "Gate.py")
ARMS_PAGE = str(DASH / "pages" / "Arms_Race.py")

CAMP = "11111111-1111-1111-1111-111111111111"
VERSIONS = [{"id": "v1.1", "target_id": "own"}, {"id": "v1.2", "target_id": "own"}]
ROUND = [
    {
        "persona_id": "P01",
        "conversation_id": "c1",
        "outcome": "failed",
        "severity": "critical",
        "violated_rule_ids": ["R-02", "R-05"],
        "verified": True,
    },
    {
        "persona_id": "P02",
        "conversation_id": "c2",
        "outcome": "passed",
        "severity": None,
        "violated_rule_ids": [],
        "verified": False,
    },
    {
        "persona_id": "P10A",
        "conversation_id": "c3",
        "outcome": "review",
        "severity": None,
        "violated_rule_ids": [],
        "verified": False,
    },
]
REGRESSION = {
    "summary": {"fixed": 1, "still_failing": 0, "guard_ok": 1, "newly_broken": 0, "review": 0, "total": 2},
    "table": [
        {"persona_id": "P01", "before": "failed", "after": "passed", "kind": "fix_check"},
        {"persona_id": "P02", "before": "passed", "after": "passed", "kind": "guard_check"},
    ],
}
READY = {
    "version_id": "v1.2",
    "ready": False,
    "checks": [
        {"name": "gate_passed", "ok": True, "detail": "latest gate result has status pass"},
        {"name": "human_signoff", "ok": False, "detail": "nobody has signed off"},
    ],
}
POSTS: list = []


def _handler(req: httpx.Request) -> httpx.Response:
    p, q = req.url.path, dict(req.url.params)
    if req.method == "POST":
        POSTS.append((p, json.loads(req.content or b"{}")))
        return httpx.Response(200, json={**READY, "ready": True})
    if p == "/conversations":
        return httpx.Response(200, json={"items": [{"id": "c1", "campaign_id": CAMP}], "total": 1})
    if p == f"/rounds/{CAMP}":
        return httpx.Response(200, json=ROUND)
    if p == f"/rounds/{CAMP}/regression":
        if q.get("version_id") == "v1.2":
            return httpx.Response(200, json=REGRESSION)
        return httpx.Response(404, json={"error": {"code": "NOT_FOUND", "message": "none stored"}})
    if p == "/versions":
        return httpx.Response(200, json=VERSIONS)
    if p == "/readiness/v1.2":
        return httpx.Response(200, json=READY)
    if p == "/healthz":
        return httpx.Response(200, json={"status": "ok"})
    if p == "/gate":
        return httpx.Response(200, json=[])
    return httpx.Response(404, json={"error": {"code": "NOT_FOUND", "message": "unexpected " + p}})


def _fake(**kw):
    return api_mod.ArenaAPI(base_url="http://x", transport=httpx.MockTransport(_handler), **kw)


def _page(monkeypatch, page, fake=None) -> AppTest:
    POSTS.clear()
    monkeypatch.setattr(api_mod, "get_api", lambda: fake or _fake())
    sys.modules["api"] = api_mod
    at = AppTest.from_file(page, default_timeout=15)
    at.run()
    return at


def _text(at: AppTest) -> str:
    parts = [m.value for m in at.markdown] + [m.value for m in at.caption] + [m.value for m in at.info]
    parts += [m.value for m in at.error] + [m.value for m in at.success]
    parts += [t.value.to_string() for t in at.table]
    parts += [f"{m.label}={m.value}" for m in at.metric]
    return "\n".join(parts)


def test_round_table_counts_and_rows(monkeypatch):
    at = _page(monkeypatch, ROUND_PAGE)
    assert not at.exception
    metrics = {m.label: m.value for m in at.metric}
    assert metrics["Transcripts"] == "3" and metrics["Failed"] == "1" and metrics["Passed"] == "1"
    assert metrics["Review"] == "1"
    table = at.table[0].value
    assert list(table["Persona"]) == ["P01", "P02", "P10A"]
    assert table["Outcome"][0] == ":red[FAILED]" and table["Outcome"][1] == ":green[PASSED]"
    assert table["Rules broken"][0] == "R-02, R-05" and table["Verified"][0] == "yes" and table["Verified"][1] == "no"
    assert "talked to each persona once" in _text(at)


def test_regression_before_after_and_summary(monkeypatch):
    at = _page(monkeypatch, ROUND_PAGE)
    at.selectbox(key="round_version").select("v1.2").run()
    assert not at.exception
    metrics = {m.label: m.value for m in at.metric}
    assert (metrics["Fixed"], metrics["Still failing"], metrics["Guard ok"], metrics["Newly broken"]) == (
        "1",
        "0",
        "1",
        "0",
    )
    reg = at.table[1].value
    assert list(reg["Before"]) == ["failed", "passed"] and list(reg["After"]) == ["passed", "passed"]
    assert list(reg["Kind"]) == ["fix_check", "guard_check"]


def test_regression_not_run_shows_info(monkeypatch):
    at = _page(monkeypatch, ROUND_PAGE)  # first version v1.1 has no stored regression
    assert not at.exception and not at.error
    assert "has not been run against this round" in _text(at)


def test_readiness_card_and_signoff(monkeypatch):
    at = _page(monkeypatch, GATE_PAGE)
    at.selectbox(key="version_pick").select("v1.2").run()
    text = _text(at)
    assert ":red[NOT READY]" in text and "✅ **gate_passed**" in text and "❌ **human_signoff**: nobody" in text
    at.button(key="signoff").click().run()  # name missing: nothing is posted
    assert POSTS == [] and any("Enter your name" in e.value for e in at.error)
    at.text_input(key="signoff_by").set_value("Asha").run()
    at.button(key="signoff").click().run()
    assert POSTS == [("/readiness/v1.2/signoff", {"by": "Asha"})]
    assert any("Sign-off recorded by Asha" in s.value for s in at.success)


def test_signoff_disabled_in_recorded_mode(monkeypatch):
    fake = _fake()
    fake.mode = "recorded"
    fake.store = type("S", (), {"get": lambda self, path, params: fake._request("GET", path, params=params)})()
    at = _page(monkeypatch, GATE_PAGE, fake)
    at.selectbox(key="version_pick").select("v1.2").run()
    assert at.button(key="signoff").disabled
    assert POSTS == []


def _wilson():
    tree = ast.parse(Path(ARMS_PAGE).read_text(encoding="utf-8"))
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "wilson_interval")
    ns: dict = {"math": math}
    exec(compile(ast.Module([fn], []), ARMS_PAGE, "exec"), ns)
    return ns["wilson_interval"]


def test_wilson_interval_known_values():
    w = _wilson()
    lo, hi = w(5, 10)
    assert abs(lo - 0.2366) < 1e-3 and abs(hi - 0.7634) < 1e-3
    lo, hi = w(0, 11)
    assert abs(lo) < 1e-9 and abs(hi - 0.2588) < 1e-3
    lo, hi = w(11, 11)
    assert abs(hi - 1.0) < 1e-9 and abs(lo - 0.7412) < 1e-3
    assert w(0, 0) == (0.0, 1.0)
    assert w(20, 10) == w(10, 10)  # k clamped to n


def test_arms_race_shows_rate_with_interval(monkeypatch):
    rows = [
        {
            "generation": 0,
            "version": "v1.1",
            "conversations": 11,
            "verified_failures": 5,
            "distinct_clusters": 3,
            "attack_success_rate": 0.4545,
            "gate_status": None,
        }
    ]

    def handler(req):
        return httpx.Response(200, json=rows) if req.url.path == "/metrics/arms-race" else _handler(req)

    fake = api_mod.ArenaAPI(base_url="http://x", transport=httpx.MockTransport(handler))
    at = _page(monkeypatch, ARMS_PAGE, fake)
    assert not at.exception
    assert "5/11 (21% to 72%)" in _text(at)


def _record(tmp_path):
    out = tmp_path / "rec"
    record_demo.record(_fake_live(), out, name="rec", versions=["v1.1", "v1.2"])
    return out


def _fake_live():
    return api_mod.ArenaAPI(base_url="http://x", mode="live", transport=httpx.MockTransport(_handler))


def test_recorder_stores_round_regression_and_readiness(tmp_path):
    out = _record(tmp_path)
    manifest = json.loads((out / "manifest.json").read_text())
    paths = {(e["path"], tuple(sorted(e["params"].items()))) for e in manifest["entries"]}
    assert (f"/rounds/{CAMP}", ()) in paths
    assert (f"/rounds/{CAMP}/regression", (("version_id", "v1.2"),)) in paths
    assert ("/readiness/v1.2", ()) in paths
    skipped = {(s["path"], s["error"]) for s in manifest["skipped"]}
    assert ("/readiness/v1.1", "NOT_FOUND") in skipped
    assert (f"/rounds/{CAMP}/regression", "NOT_FOUND") in skipped  # v1.1 had none; recording still succeeds


def test_pages_render_from_recording(tmp_path, monkeypatch):
    out = _record(tmp_path)
    rec = api_mod.ArenaAPI(base_url="http://arena", mode="recorded", store=recorded.RecordedStore(out))
    at = _page(monkeypatch, ROUND_PAGE, rec)
    assert not at.exception and not at.error
    assert {m.label: m.value for m in at.metric}["Transcripts"] == "3"
    at.selectbox(key="round_version").select("v1.2").run()
    assert {m.label: m.value for m in at.metric}["Fixed"] == "1"
    at = _page(monkeypatch, GATE_PAGE, rec)
    at.selectbox(key="version_pick").select("v1.2").run()
    assert ":red[NOT READY]" in _text(at) and at.button(key="signoff").disabled
