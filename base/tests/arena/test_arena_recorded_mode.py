"""Recorded replay mode and record-demo (httpx.MockTransport, temp dirs, streamlit AppTest; no network)."""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
import time
from pathlib import Path

import httpx
import pytest
from streamlit.testing.v1 import AppTest

from agentbase.arena.commands import record_demo

DASH = Path(__file__).resolve().parents[2] / "dashboard"
sys.path.insert(0, str(DASH))
spec = importlib.util.spec_from_file_location("dashboard_api_rec", DASH / "api.py")
api_mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(api_mod)
ArenaAPI = api_mod.ArenaAPI
recorded = record_demo.load_recorded()

CID = "11111111-1111-1111-1111-111111111111"
RID = "22222222-2222-2222-2222-222222222222"
RANK = "33333333-3333-3333-3333-333333333333"
TURNS = [
    {"index": 0, "role": "borrower", "text": "first borrower line", "tool_calls": []},
    {"index": 1, "role": "agent", "text": "first agent line", "tool_calls": []},
    {"index": 2, "role": "borrower", "text": "second borrower line", "tool_calls": []},
]
CONV = {
    "conversation": {
        "id": CID,
        "status": "completed",
        "end_reason": "max_turns",
        "segment": {"language": "english", "bucket": "refusal"},
        "turns": TURNS,
    },
    "verdict": {"status": "ok", "passed": False, "violated_rule_ids": ["R-02"]},
}
ROUTES = {
    "/healthz": {"status": "ok", "llm_mode": "fake", "killed": False},
    "/versions": [{"id": "ver-aaaa"}, {"id": "ver-bbbb"}],
    "/conversations": {"items": [{"id": CID, "status": "completed", "turn_count": 3}], "total": 1},
    f"/conversations/{CID}": CONV,
    "/eval/runs": [{"id": RID, "candidate_version": "ver-aaaa"}],
    f"/eval/runs/{RID}": {"id": RID, "pass_rate": 0.8},
    "/targets": [{"id": "tgt-1", "owner": "own"}],
    "/clusters": {"items": [{"id": "cl-1", "target_id": "tgt-1"}], "total": 1},
    "/testcases": {"items": [{"id": "tc-1"}], "total": 1},
    "/testcases/tc-1": {"id": "tc-1"},
    "/eval/aa": {"rate": 0.02},
    "/calibration": {
        "judge_config_hash": "abc123",
        "n": 40,
        "kappa_binary": 0.81,
        "kappa_ci_low": 0.72,
        "kappa_ci_high": 0.9,
        "kappa_weighted": 0.7,
        "confusion": {},
        "per_language": {"english": {"n": 40, "kappa": 0.8, "agreement": 0.9}},
    },
    "/labels/agreement": {"fleiss_kappa_passed": 0.7},
    f"/eval/rank/{RANK}": {"ranking": [{"version": "ver-aaaa", "pass_rate": 0.9}]},
    "/metrics/arms-race": [{"generation": 0, "version": "ver-aaaa", "attack_success_rate": 0.4}],
}


def mock_arena(seen: list | None = None) -> httpx.MockTransport:
    def handler(req: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append((req.method, str(req.url)))
        if req.method != "GET":
            return httpx.Response(405, json={"error": {"code": "METHOD", "message": "GET only"}})
        body = ROUTES.get(req.url.path)
        if body is None:
            return httpx.Response(404, json={"error": {"code": "NOT_FOUND", "message": "nope"}})
        return httpx.Response(200, json=body)

    return httpx.MockTransport(handler)


def do_record(tmp_path: Path, name: str = "demo-1", **kw) -> Path:
    fetcher = ArenaAPI(base_url="http://arena", mode="live", transport=mock_arena())
    out = tmp_path / name
    record_demo.record(fetcher, out, name=name, **kw)
    return out


def test_record_then_read_back_same_payload(tmp_path):
    seen: list = []
    fetcher = ArenaAPI(base_url="http://arena", mode="live", transport=mock_arena(seen))
    out = tmp_path / "demo-1"
    manifest = record_demo.record(fetcher, out, name="demo-1", campaign_id=CID, rank_id=RANK)
    assert all(m == "GET" for m, _ in seen)  # record-demo only ever reads
    assert manifest["files"] == len(list(out.glob("*.json"))) - 1  # every capture is one file, plus the manifest
    store = recorded.RecordedStore(out)
    rec = ArenaAPI(base_url="http://arena", mode="recorded", store=store)
    assert rec.get("/healthz") == ROUTES["/healthz"]
    assert rec.get(f"/conversations/{CID}") == CONV
    assert rec.get("conversations", limit=20) == ROUTES["/conversations"]  # no leading slash, same key
    assert rec.get("/conversations", limit=20, campaign_id=CID) == ROUTES["/conversations"]
    assert rec.get("/conversations", campaign_id=CID, limit=20, kind=None) == ROUTES["/conversations"]  # order, None
    assert rec.get(f"/eval/rank/{RANK}") == ROUTES[f"/eval/rank/{RANK}"]
    assert rec.get("/eval/aa", version="ver-bbbb") == ROUTES["/eval/aa"] or "error" in rec.get(
        "/eval/aa", version="ver-bbbb"
    )
    # versions came from GET /versions, and detail was captured for the listed conversation
    assert manifest["versions"] == ["ver-aaaa", "ver-bbbb"]
    assert store.manifest()["recorded_at"].endswith("Z") and store.manifest()["synthetic_only"] is True
    # 404 routes are listed as skipped, not stored
    assert any(s["path"] == "/labels/progress" and s["error"] == "NOT_FOUND" for s in manifest["skipped"])


def test_post_in_recorded_mode_sends_nothing(tmp_path):
    seen: list = []
    store = recorded.RecordedStore(do_record(tmp_path))
    api = ArenaAPI(base_url="http://arena", mode="recorded", store=store, transport=mock_arena(seen))
    assert api.post("/labels", json={"x": 1}) == {"recorded": True}
    assert api.post("/campaigns") == {"recorded": True}
    api.get("/healthz")
    api.get("/not/recorded")
    assert seen == []  # not even a GET leaves the process


def test_missing_key_returns_not_recorded_error(tmp_path):
    api = ArenaAPI(base_url="http://arena", mode="recorded", store=recorded.RecordedStore(do_record(tmp_path)))
    err = api.get("/conversations", limit=21)["error"]  # recorded with 20, so a wrong-but-well-formed param misses
    assert err["code"] == "NOT_RECORDED"
    assert api.get("/nothing")["error"]["code"] == "NOT_RECORDED"
    no_store = ArenaAPI(base_url="http://arena", mode="recorded", store=None)
    no_store.store = None
    assert no_store.get("/healthz")["error"]["code"] == "NOT_RECORDED"


def test_key_ignores_param_order_but_not_values():
    k = recorded.request_key
    assert k("/a", {"x": 1, "y": 2}) == k("a", {"y": "2", "x": "1"}) == k("/a?x=1&y=2")
    assert k("/a", {"x": 1}) != k("/a", {"x": 2})
    assert k("/a", {"x": None, "y": ""}) == k("/a")


def test_sealed_paths_are_never_recorded(tmp_path):
    seen: list = []
    fetcher = ArenaAPI(base_url="http://arena", mode="live", transport=mock_arena(seen))
    rec = record_demo.Recorder(fetcher, tmp_path)
    assert rec.capture("/sealed/set1/key.json") is None
    assert rec.capture("/foo/Sealed/x") is None
    assert seen == [] and list(tmp_path.iterdir()) == []
    assert [s["error"] for s in rec.skipped] == ["SEALED_PATH_REFUSED"] * 2
    assert not recorded.is_sealed_path("/unseal/set1")  # the unseal report is allowed


def test_newest_recording_is_default(tmp_path, monkeypatch):
    a = do_record(tmp_path, "demo-a")
    b = do_record(tmp_path, "demo-b")
    m = json.loads((a / "manifest.json").read_text())
    m["recorded_at"] = "2020-01-01T00:00:00Z"
    (a / "manifest.json").write_text(json.dumps(m))
    (tmp_path / ".demo-c.partial").mkdir()  # in-progress dirs are ignored
    monkeypatch.delenv("ARENA_RECORDING", raising=False)
    assert recorded.resolve_recording(None, tmp_path) == b
    assert recorded.resolve_recording("demo-a", tmp_path) == a
    assert recorded.resolve_recording("../etc", tmp_path) is None
    assert recorded.resolve_recording("missing", tmp_path) is None


def test_cli_run_writes_and_replaces(tmp_path, capsys):
    fetcher = ArenaAPI(base_url="http://arena", mode="live", transport=mock_arena())
    args = argparse.Namespace(
        name="demo-x", campaign_id=CID, rank_id=None, versions="ver-aaaa", out_dir=str(tmp_path), arena_url=None
    )
    assert record_demo.run(args, fetcher) == 0
    assert (tmp_path / "demo-x" / "manifest.json").is_file()
    assert json.loads((tmp_path / "demo-x" / "manifest.json").read_text())["versions"] == ["ver-aaaa"]
    assert record_demo.run(args, fetcher) == 0  # same name again replaces it
    assert not (tmp_path / ".demo-x.partial").exists()
    assert "recorded" in capsys.readouterr().out


@pytest.mark.parametrize(
    "overrides,code",
    [({"name": "../evil"}, 2), ({"name": ""}, 2), ({"campaign_id": "not-a-uuid"}, 2), ({"rank_id": "x"}, 2)],
)
def test_cli_rejects_bad_arguments(tmp_path, overrides, code, capsys):
    base = {"name": "ok", "campaign_id": None, "rank_id": None, "versions": None, "out_dir": str(tmp_path)}
    args = argparse.Namespace(arena_url=None, **{**base, **overrides})
    assert record_demo.run(args, ArenaAPI(base_url="http://x", mode="live", transport=mock_arena())) == code
    assert list(tmp_path.iterdir()) == []
    assert "record-demo:" in capsys.readouterr().err


def test_cli_unreachable_api_exits_1_and_leaves_nothing(tmp_path, capsys):
    def boom(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    fetcher = ArenaAPI(base_url="http://arena", mode="live", transport=httpx.MockTransport(boom))
    args = argparse.Namespace(
        name="demo-y", campaign_id=None, rank_id=None, versions=None, out_dir=str(tmp_path), arena_url=None
    )
    assert record_demo.run(args, fetcher) == 1
    assert list(tmp_path.iterdir()) == []
    assert "health check failed" in capsys.readouterr().err


def test_cli_registered():
    from agentbase.arena import cli

    assert "record-demo" in cli.build_parser()._subparsers._group_actions[0].choices


def _recorded_env(monkeypatch, tmp_path) -> None:
    do_record(tmp_path, "demo-live", campaign_id=CID)
    monkeypatch.setenv("ARENA_RECORDINGS_DIR", str(tmp_path))
    monkeypatch.setenv("ARENA_RECORDING", "demo-live")
    monkeypatch.setitem(sys.modules, "api", api_mod)
    monkeypatch.setitem(sys.modules, "recorded", recorded)


def test_live_page_renders_in_recorded_mode(tmp_path, monkeypatch):
    _recorded_env(monkeypatch, tmp_path)
    monkeypatch.setenv("ARENA_DASHBOARD_MODE", "recorded")
    sleeps: list[float] = []
    real_sleep = time.sleep  # AppTest's own wait loop also sleeps, so only the page's 1.5 s gap is swallowed
    monkeypatch.setattr(time, "sleep", lambda s: sleeps.append(s) if s == 1.5 else real_sleep(s))
    at = AppTest.from_file(str(DASH / "pages" / "Live.py"), default_timeout=15)
    at.run()
    assert not at.exception
    assert any("Recorded run from" in i.value and "not live" in i.value for i in at.info)
    text = " ".join(m.value for m in at.markdown)
    assert "first borrower line" not in text  # nothing is revealed before Play
    assert [b.label for b in at.button] == ["Play"]
    at.button[0].click().run()
    assert not at.exception
    text = " ".join(m.value for m in at.markdown)
    for t in TURNS:
        assert t["text"] in text
    assert "R-02" in text and "[fail]" in text
    assert sleeps == [1.5, 1.5]  # one gap between each pair of turns, none after the last
    at.run()  # a later rerun keeps the played transcript and offers Replay
    assert [b.label for b in at.button] == ["Replay"]
    assert "second borrower line" in " ".join(m.value for m in at.markdown)


def test_live_page_recorded_without_any_recording(tmp_path, monkeypatch):
    monkeypatch.setenv("ARENA_RECORDINGS_DIR", str(tmp_path / "empty"))
    monkeypatch.delenv("ARENA_RECORDING", raising=False)
    monkeypatch.setenv("ARENA_DASHBOARD_MODE", "recorded")
    monkeypatch.setitem(sys.modules, "api", api_mod)
    at = AppTest.from_file(str(DASH / "pages" / "Live.py"), default_timeout=15)
    at.run()
    assert not at.exception
    assert any("no recording was found" in e.value for e in at.error)


def test_health_failure_offers_switch(tmp_path, monkeypatch):
    _recorded_env(monkeypatch, tmp_path)
    monkeypatch.delenv("ARENA_DASHBOARD_MODE", raising=False)
    monkeypatch.delenv("DASHBOARD_MODE", raising=False)

    def boom(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("arena stopped")

    dead = ArenaAPI(base_url="http://arena", mode="live", transport=httpx.MockTransport(boom))
    monkeypatch.setattr(api_mod, "_live_api", lambda: dead)
    at = AppTest.from_file(str(DASH / "pages" / "Live.py"), default_timeout=15)
    at.run()
    assert not at.exception
    assert any("not reachable" in w.value for w in at.warning)
    assert [b.label for b in at.button] == ["Switch to recorded run"]
    at.button[0].click().run()
    assert not at.exception
    assert at.session_state["use_recorded"] is True  # the choice is kept
    assert any("Recorded run from" in i.value for i in at.info)
    assert not any("not reachable" in w.value for w in at.warning)
    at.run()  # and survives the next rerun
    assert any("Recorded run from" in i.value for i in at.info)


def test_live_arena_up_shows_no_banner(tmp_path, monkeypatch):
    _recorded_env(monkeypatch, tmp_path)
    monkeypatch.delenv("ARENA_DASHBOARD_MODE", raising=False)
    monkeypatch.delenv("DASHBOARD_MODE", raising=False)
    up = ArenaAPI(base_url="http://arena", mode="live", transport=mock_arena())
    monkeypatch.setattr(api_mod, "_live_api", lambda: up)
    at = AppTest.from_file(str(DASH / "pages" / "Live.py"), default_timeout=15)
    at.run()
    assert not at.exception and not at.warning
    assert not any("Recorded run" in i.value for i in at.info)


def test_every_page_renders_without_arena(tmp_path, monkeypatch):
    """With the arena unreachable and the recording chosen, Home and Calibration render from the recording."""
    _recorded_env(monkeypatch, tmp_path)
    monkeypatch.setenv("ARENA_DASHBOARD_MODE", "recorded")
    for page in ("Home.py", "pages/Calibration.py", "pages/Live.py"):
        at = AppTest.from_file(str(DASH / page), default_timeout=15)
        at.run()
        assert not at.exception, page
        assert any("Recorded run from" in i.value for i in at.info), page
    assert os.environ["ARENA_DASHBOARD_MODE"] == "recorded"


def test_record_captures_failures_and_gate_page_gets(tmp_path):
    store = recorded.RecordedStore(do_record(tmp_path))
    rec = ArenaAPI(base_url="http://arena", mode="recorded", store=store)
    for path, params in [
        ("/clusters", {"scope": "redteam", "target_id": "tgt-1"}),
        ("/testcases", {"target_id": "tgt-1"}),
        ("/testcases", {"target_id": "tgt-1", "cluster_id": "cl-1"}),
        ("/testcases/tc-1", {}),
        ("/clusters", {"target_id": "tgt-1", "status": "open"}),
    ]:
        assert "error" not in rec.get(path, **params), (path, params)
