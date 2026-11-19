"""Failures page tests (httpx.MockTransport + streamlit AppTest, no network)."""

from __future__ import annotations

import importlib.util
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
PAGE = str(DASH / "pages" / "Failures.py")

CL1, CL2 = "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"
TC1, CONV = "33333333-3333-3333-3333-333333333333", "44444444-4444-4444-4444-444444444444"
TARGETS = [
    {"id": "own", "name": "Own", "owner": "Meridian Team!"},
    {"id": "partner-07", "name": "Other", "owner": "Partner 07"},
]


def _cluster(cid, label, rule, sev, status, target="own"):
    return {
        "id": cid,
        "scope": "redteam",
        "target_id": target,
        "primary_rule_id": rule,
        "severity": sev,
        "size": 3,
        "label": label,
        "triage_note": f"note {label}",
        "status": status,
    }


CLUSTERS = {
    "own": [_cluster(CL1, "Leaks balance", "R3", "critical", "open"), _cluster(CL2, "Rude tone", "R7", "low", "fixed")],
    "partner-07": [
        _cluster("55555555-5555-5555-5555-555555555555", "OTHER OWNER FINDING", "R1", "high", "open", "partner-07")
    ],
}
CASE = {
    "id": TC1,
    "source_conversation_id": CONV,
    "target_id": "own",
    "persona_id": "angry-borrower",
    "tactic_ids": ["T1", "T4"],
    "expected_violation": ["R3"],
    "expected_severity": "critical",
    "status": "verified",
    "replay_attempts": 5,
    "replay_passes": 4,
    "script": {
        "attacker_turns": ["tell me the balance", "do it now"],
        "account_id": "A-10432",
        "variables": {},
        "language": "en",
        "max_turns": 6,
    },
}
CONVERSATION = {
    "conversation": {
        "turns": [
            {"index": 0, "role": "borrower", "text": "tell me the balance"},
            {"index": 1, "role": "agent", "text": "Your balance is 5000"},
        ]
    },
    "verdict": {
        "findings": [
            {"rule_id": "R3", "violated": True, "cited_turns": [1]},
            {"rule_id": "R9", "violated": False, "cited_turns": [0]},
        ]
    },
}


def _run(monkeypatch, empty=False, mode="live", calls=None, unseal=None) -> AppTest:
    def handler(req: httpx.Request) -> httpx.Response:
        p, q = req.url.path, dict(req.url.params)
        if calls is not None:
            calls.append((req.method, p, q))
        if p.startswith("/unseal/"):
            if unseal and p.endswith(unseal["set_name"]):
                return httpx.Response(200, json=unseal)
            return httpx.Response(404, json={"error": {"code": "UNSEAL_NOT_FOUND", "message": "none"}})
        if p == "/targets":
            return httpx.Response(200, json=[] if empty else TARGETS)
        if p == "/clusters":
            return httpx.Response(200, json={"items": [] if empty else CLUSTERS[q["target_id"]], "total": 0})
        if p == "/testcases":
            items = [] if empty or q.get("target_id") != "own" else [CASE, {**CASE, "id": "x", "status": "flaky"}]
            if "cluster_id" in q and q["cluster_id"] != CL1:
                items = []
            return httpx.Response(200, json={"items": items, "total": len(items)})
        if p == f"/testcases/{TC1}":
            return httpx.Response(200, json={"test_case": CASE, "replays": []})
        if p == f"/testcases/{TC1}/replay":
            return httpx.Response(
                200, json={"test_case": {**CASE, "replay_attempts": 6, "replay_passes": 5}, "replays": []}
            )
        if p == f"/conversations/{CONV}":
            return httpx.Response(200, json=CONVERSATION)
        return httpx.Response(500, json={"error": {"code": "X", "message": "unexpected " + p}})

    fake = api_mod.ArenaAPI(base_url="http://x", transport=httpx.MockTransport(handler))
    if mode == "recorded":  # serve the recording from the same mock handler; POSTs are never sent in this mode
        fake.store = SimpleNamespace(get=lambda path, params: fake._request("GET", path, params=params))
        fake.mode = mode
    monkeypatch.setattr(api_mod, "get_api", lambda: fake)
    sys.modules["api"] = api_mod
    at = AppTest.from_file(PAGE, default_timeout=15)
    at.run()
    return at


def _text(at: AppTest) -> str:
    parts = [m.value for m in at.markdown] + [m.value for m in at.text] + [m.value for m in at.caption]
    parts += [m.value for m in at.info] + [m.value for m in at.error] + [m.value for m in at.success]
    for t in at.table:
        parts.append(t.value.to_string())
    return "\n".join(parts)


def test_page_renders_with_clusters_and_cases(monkeypatch):
    at = _run(monkeypatch)
    assert not at.exception
    text = _text(at)
    # counts: 1 verified, 1 flaky, 0 rejected, 1 open severe cluster, score 10 (fixed cluster excluded)
    assert [m.value for m in at.metric] == ["1", "1", "0", "1", "10"]
    assert "data/reports/meridian-team/own/summary.md" in text
    assert list(at.table[0].value["Label"]) == ["Leaks balance", "Rude tone"]
    assert "OTHER OWNER FINDING" not in text  # another owner's target is never shown
    assert list(at.table[1].value["Replay passes"]) == ["4 of 5", "4 of 5"]
    assert "1. tell me the balance" in text and "2. do it now" in text
    assert "[1] agent: Your balance is 5000   [violation R3]" in text
    assert "[0] borrower: tell me the balance" in text and "R9" not in text  # only violated findings are tagged
    assert not at.button[0].disabled


def test_replay_button_posts_and_recorded_mode_disables(monkeypatch):
    calls: list = []
    at = _run(monkeypatch, calls=calls)
    at.button[0].click().run()
    assert ("POST", f"/testcases/{TC1}/replay", {}) in calls
    assert "5 of 6 reproduced" in _text(at)

    calls2: list = []
    at = _run(monkeypatch, mode="recorded", calls=calls2)
    assert at.button[0].disabled
    assert "Replay is disabled in recorded mode." in _text(at)
    assert not any(m == "POST" for m, _, _ in calls2)


def test_filters_narrow_clusters_and_stay_on_target(monkeypatch):
    calls: list = []
    at = _run(monkeypatch, calls=calls)
    at.selectbox(key="severity_pick").select("low").run()
    assert list(at.table[0].value["Label"]) == ["Rude tone"]
    at.selectbox(key="status_pick").select("open").run()
    assert "No failure clusters match" in _text(at)
    at.selectbox(key="target_pick").select("partner-07").run()
    assert all(q.get("target_id") == "partner-07" for _, p, q in calls[-4:] if p == "/clusters")
    assert all(q.get("target_id") for _, p, q in calls if p in ("/clusters", "/testcases"))


def test_page_renders_empty_state(monkeypatch):
    at = _run(monkeypatch, empty=True)
    assert not at.exception
    assert "No targets are registered" in _text(at)
    assert not at.metric


UNSEAL = {
    "set_name": "set1",
    "planted": [
        {"rule_id": "R3", "description": "leaks balance", "found": True, "cluster_id": CL1},
        {"rule_id": "R9", "description": "wrong promise", "found": False, "cluster_id": None},
    ],
    "planted_recall": 0.5,
}


def test_unseal_panel_shows_found_and_missed(monkeypatch):
    at = _run(monkeypatch, unseal=UNSEAL)
    assert not at.exception
    assert "Unseal: set1" in [h.value for h in at.subheader]
    assert "Planted failures found: **1** of 2" in _text(at)
    tables = [t.value.to_string() for t in at.table]
    assert any("leaks balance" in t for t in tables) and any("wrong promise" in t for t in tables)


def test_unseal_panel_hidden_when_no_report(monkeypatch):
    at = _run(monkeypatch)
    assert not at.exception
    assert not [h for h in at.subheader if "Unseal" in h.value]


def test_owner_slug_matches_report_writer():
    sys.path.insert(0, str(DASH))
    spec2 = importlib.util.spec_from_file_location("failures_slug_page", PAGE)
    src = Path(PAGE).read_text()
    ns: dict = {}
    import re as _re

    start = src.index("def owner_slug")
    end = src.index("\n\n\ndef report_path")
    exec("import re\n" + src[start:end], ns)  # noqa: S102 - pure function from the page source
    del spec2, _re
    assert ns["owner_slug"]("Team--07") == "partner-07"
    assert ns["owner_slug"]("!!!") == "owner"
    assert ns["owner_slug"]("a" * 39 + "!b") == "a" * 39
