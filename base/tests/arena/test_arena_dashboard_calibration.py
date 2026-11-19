"""Calibration page tests (httpx.MockTransport + streamlit AppTest, no network)."""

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
PAGE = str(DASH / "pages" / "Calibration.py")

REPORT = {
    "judge_config_hash": "abc123def456",
    "split": "holdout",
    "n": 70,
    "kappa_binary": 0.81,
    "kappa_ci_low": 0.72,
    "kappa_ci_high": 0.9,
    "kappa_weighted": 0.64,
    "confusion": {
        "human_pass__judge_pass": 30,
        "human_pass__judge_fail": 4,
        "human_fail__judge_pass": 3,
        "human_fail__judge_fail": 30,
        "human_fail__judge_needs_review": 3,
    },
    "per_language": {
        "en": {"n": 40, "kappa": 0.85, "agreement": 0.93, "n_needs_review": 1},
        "hi": {"n": 30, "kappa": 0.5, "agreement": 0.8, "n_needs_review": 2},
    },
    "n_needs_review": 3,
    "forced": False,
}
AGREEMENT = {
    "n_shared_complete": 20,
    "fleiss_kappa_passed": 0.65,
    "pairwise_cohen": {"a|b": 0.7},
    "mean_abs_quality_diff": 0.4,
}


CONFIG = {
    "judge_config_hash": "abc123def456",
    "frozen": True,
    "calibrated": True,
    "provider": "fake",
    "model": "fake-judge",
    "ensemble_k": 3,
}


def _run(monkeypatch, report, agreement=AGREEMENT, config=CONFIG) -> AppTest:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/calibration":
            if report is None:
                return httpx.Response(404, json={"error": {"code": "NOT_FOUND", "message": "none"}})
            return httpx.Response(200, json=report)
        if req.url.path == "/judge/config":
            if config is None:
                return httpx.Response(404, json={"error": {"code": "NOT_FOUND", "message": "none"}})
            return httpx.Response(200, json=config)
        if req.url.path == "/labels/agreement":
            return httpx.Response(200, json=agreement)
        return httpx.Response(500, json={"error": {"code": "X", "message": "unexpected"}})

    fake = api_mod.ArenaAPI(base_url="http://x", transport=httpx.MockTransport(handler))
    monkeypatch.setattr(api_mod, "get_api", lambda: fake)
    sys.modules["api"] = api_mod
    at = AppTest.from_file(PAGE, default_timeout=15)
    at.run()
    return at


def _text(at: AppTest) -> str:
    parts = [m.value for m in at.markdown] + [m.value for m in at.error] + [m.value for m in at.warning]
    parts += [str(m.value) for m in at.metric] + [c.value for c in at.caption]
    for t in at.table:
        parts.append(t.value.to_string())
    return "\n".join(parts)


def test_page_renders_with_report(monkeypatch):
    at = _run(monkeypatch, REPORT)
    assert not at.exception
    text = _text(at)
    assert "abc123def456" in text and "Frozen:** yes" in text and "Calibrated:** yes" in text
    assert "STALE" not in text
    assert [m.value for m in at.metric] == ["0.810", "0.720 to 0.900", "0.640"]
    assert "[PASS: interval above 0.7]" in text
    assert "0.7" in text and "FORCED" not in text
    conf = at.table[0].value
    assert conf.loc[0, "Judge: pass"] == 30 and conf.loc[1, "Judge: needs_review"] == 3
    assert conf.loc[0, "Judge: needs_review"] == 0  # missing key defaults to 0
    lang = at.table[1].value
    assert list(lang["Language"]) == ["en", "hi"] and list(lang["n"]) == [40, 30]
    assert "Needs review: 3" in text
    assert "Fleiss kappa (pass/fail): 0.650  [PASS" in text
    assert not at.code  # no calibrate command when calibrated


def test_stale_when_current_config_differs(monkeypatch):
    new = {**CONFIG, "judge_config_hash": "new999", "frozen": False, "calibrated": False}
    at = _run(monkeypatch, REPORT, config=new)
    assert not at.exception
    assert any("STALE" in w.value for w in at.warning)
    assert "Frozen:** no" in _text(at)


def test_config_unknown_when_route_fails(monkeypatch):
    at = _run(monkeypatch, REPORT, config=None)
    assert not at.exception
    assert "Current judge config: unknown" in "\n".join(m.value for m in at.markdown)
    assert not at.warning


def test_page_renders_uncalibrated_state(monkeypatch):
    at = _run(monkeypatch, None, agreement={"n_shared_complete": 0, "fleiss_kappa_passed": None, "pairwise_cohen": {}})
    assert not at.exception
    assert any("Judge not calibrated: the gate will fail" in e.value for e in at.error)
    assert at.code[0].value == 'make calibrate ARGS="--split holdout"'
    assert not at.metric
    assert "not available yet" in _text(at)


def test_forced_note_and_low_kappa_labels(monkeypatch):
    at = _run(monkeypatch, {**REPORT, "forced": True, "kappa_binary": 0.5, "kappa_ci_low": 0.3})
    assert not at.exception
    assert any("FORCED RUN" in w.value for w in at.warning)
    assert "[FAIL: kappa below 0.7]" in _text(at)


@pytest.mark.parametrize(
    "kappa,low,word",
    [(0.75, 0.6, "WARN"), (0.7, 0.7, "PASS"), (0.69, 0.6, "FAIL")],
)
def test_status_edges(kappa, low, word):
    src = (DASH / "pages" / "Calibration.py").read_text()
    ns: dict = {}
    start = src.index("MIN_KAPPA")
    end = src.index("def fmt")
    exec(src[start:end], ns)  # noqa: S102 - pure helper from our own page
    assert ns["kappa_status"](kappa, low)[0].startswith(word)


def test_page_survives_api_down(monkeypatch):
    def boom(req):
        raise httpx.ConnectError("down")

    fake = api_mod.ArenaAPI(base_url="http://x", transport=httpx.MockTransport(boom))
    monkeypatch.setattr(api_mod, "get_api", lambda: fake)
    sys.modules["api"] = api_mod
    at = AppTest.from_file(PAGE, default_timeout=15)
    at.run()
    assert not at.exception
    assert len(at.error) == 2
