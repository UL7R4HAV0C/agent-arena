"""Arms Race page tests (httpx.MockTransport + streamlit AppTest, no network)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import httpx
from streamlit.testing.v1 import AppTest

DASH = Path(__file__).resolve().parents[2] / "dashboard"
sys.path.insert(0, str(DASH))
spec = importlib.util.spec_from_file_location("dashboard_api", DASH / "api.py")
api_mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(api_mod)
PAGE = str(DASH / "pages" / "Arms_Race.py")

CID = "11111111-1111-1111-1111-111111111111"
G0 = {
    "generation": 0,
    "version": "ver-aaaa",
    "conversations": 10,
    "verified_failures": 5,
    "distinct_clusters": 3,
    "attack_success_rate": 0.5,
    "gate_status": "failed",
}
G1 = {
    **G0,
    "generation": 1,
    "version": "ver-bbbb",
    "verified_failures": 2,
    "distinct_clusters": 1,
    "attack_success_rate": 0.2,
    "gate_status": "passed",
}
CAMPAIGN = {
    "id": CID,
    "coverage": [
        {"persona_id": "P01", "tactic_id": "T-roleplay-01", "target_id": "own", "conversations": 4, "verified": 1},
        {"persona_id": "P01", "tactic_id": "T-newthing-01", "target_id": "own", "conversations": 3, "verified": 2},
        {"persona_id": "P02", "tactic_id": "T-newthing-01", "target_id": "own", "conversations": 2, "verified": 1},
    ],
}


def _run(monkeypatch, rows, campaign_id=None, error=False) -> AppTest:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/metrics/arms-race":
            if error:
                return httpx.Response(500, json={"error": {"code": "BOOM", "message": "metrics down"}})
            return httpx.Response(200, json=rows)
        if req.url.path == f"/campaigns/{CID}":
            return httpx.Response(200, json=CAMPAIGN)
        return httpx.Response(500, json={"error": {"code": "X", "message": "unexpected " + req.url.path}})

    fake = api_mod.ArenaAPI(base_url="http://x", transport=httpx.MockTransport(handler))
    monkeypatch.setattr(api_mod, "get_api", lambda: fake)
    sys.modules["api"] = api_mod
    at = AppTest.from_file(PAGE, default_timeout=15)
    if campaign_id:
        at.session_state["arms_campaign"] = campaign_id
    at.run()
    return at


def _text(at: AppTest) -> str:
    parts = [m.value for m in at.markdown] + [m.value for m in at.caption] + [m.value for m in at.info]
    parts += [m.value for m in at.error] + [m.value for m in at.subheader]
    for t in at.table:
        parts.append(t.value.to_string())
    return "\n".join(parts)


def _charts(at: AppTest) -> list[dict]:
    return [json.loads(c.proto.spec) for c in at.get("vega_lite_chart")]


def test_page_renders_with_two_generations(monkeypatch):
    at = _run(monkeypatch, [G1, G0], campaign_id=CID)  # unsorted input is ordered by generation
    assert not at.exception
    text = _text(at)
    assert "Run another loop round" not in text
    rounds = at.table[0].value
    assert list(rounds["Generation"]) == [0, 1]
    assert list(rounds["Defending version"]) == ["ver-aaaa", "ver-bbbb"]
    assert list(rounds["Gate status"]) == ["failed", "passed"]
    assert list(rounds["Attack success rate"]) == ["0.500", "0.200"]
    charts = _charts(at)
    assert len(charts) == 2
    rate = charts[0]
    marks = [layer["mark"]["type"] for layer in rate["layer"]]
    assert marks == ["line", "point", "text"]  # two points are joined by a line and each carries a text label
    assert rate["layer"][2]["encoding"]["text"]["field"] == "label"  # label = generation + defending version
    y = rate["layer"][1]["encoding"]["y"]
    assert y["scale"]["domain"] == [0, 1]  # rate axis fixed to 0..1
    assert "Attack success rate" in y["title"] and "generation" in rate["layer"][1]["encoding"]["x"]["title"].lower()
    assert rate["layer"][1]["encoding"]["x"]["axis"]["tickMinStep"] == 1  # whole generations only
    bars = charts[1]
    assert bars["mark"]["type"] == "bar" and bars["encoding"]["y"]["title"] == "Count per generation"
    # coach tactics: the library one is excluded, the new one is summed across personas
    tactics = at.table[1].value
    assert list(tactics["Tactic"]) == ["T-newthing-01"]
    assert list(tactics["Conversations"]) == [5] and list(tactics["Verified failures"]) == [3]


def test_page_renders_with_single_point(monkeypatch):
    at = _run(monkeypatch, [G0])
    assert not at.exception
    assert "Run another loop round to see a trend" in _text(at)
    assert [m.value for m in at.metric] == ["0.500"]
    rate = _charts(at)[0]
    assert [layer["mark"]["type"] for layer in rate["layer"]] == ["point", "text"]  # no line: one point is no trend
    assert rate["layer"][0]["encoding"]["y"]["scale"]["domain"] == [0, 1]


def test_page_with_no_rounds_and_with_api_error(monkeypatch):
    at = _run(monkeypatch, [])
    assert not at.exception and "No loop rounds are recorded yet" in _text(at)
    at = _run(monkeypatch, [], error=True)
    assert not at.exception and "metrics down" in _text(at)


def test_malformed_rows_are_dropped(monkeypatch):
    at = _run(monkeypatch, [{"generation": "x"}, {"generation": True}, "junk", G0])
    assert not at.exception
    assert "Run another loop round to see a trend" in _text(at)
