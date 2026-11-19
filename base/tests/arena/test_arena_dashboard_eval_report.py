"""Eval Report page and chart tests (httpx.MockTransport + streamlit AppTest, no network)."""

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
import charts  # noqa: E402

PAGE = str(DASH / "pages" / "Eval_Report.py")
RUN1 = "11111111-1111-1111-1111-111111111111"
RUN2 = "22222222-2222-2222-2222-222222222222"
RANK = "99999999-9999-9999-9999-999999999999"
BUDGET = {
    "max_conversations": 10,
    "max_llm_calls": 100,
    "max_tokens": 1000,
    "max_wall_seconds": 60,
    "max_conversations_per_target": 10,
    "used_llm_calls": 42,
}


def _overall(verdict, delta=-0.01, lo=-0.03, hi=0.02):
    return [
        {
            "metric": "pass_rate",
            "baseline": 0.8,
            "candidate": 0.8 + delta,
            "delta": delta,
            "ci_low": lo,
            "ci_high": hi,
            "p_value": 0.5,
            "n_pairs": 60,
            "verdict": verdict,
        }
    ]


def _run(rid, version, verdict):
    return {
        "id": rid,
        "candidate_version": version,
        "baseline_version": "ver-base",
        "suite_id": "small",
        "seed": 7,
        "judge_config_hash": "jch-abc",
        "status": "completed",
        "n_items_planned": 60,
        "n_items_done": 60,
        "looks": 2,
        "budget": BUDGET,
        "overall": _overall(verdict),
        "duration_s": 12.5,
    }


def _seg(dim, val, delta, flagged):
    return {
        "eval_run_id": RUN1,
        "dimension": dim,
        "value": val,
        "n_pairs": 20,
        "baseline_pass_rate": 0.8,
        "candidate_pass_rate": 0.8 + delta,
        "delta": delta,
        "ci_low": delta - 0.1,
        "ci_high": delta + 0.1,
        "p_raw": 0.001,
        "p_holm": 0.004,
        "p_bh": 0.003,
        "min_effect_met": flagged,
        "flagged_regression": flagged,
    }


SEGMENTS = [_seg("language", "en", 0.0, False), _seg("language", "hi", -0.25, True)]
CLUSTER = {
    "id": "c1",
    "label": "Hindi refusals",
    "primary_rule_id": "R3",
    "severity": "high",
    "size": 4,
    "triage_note": "model drops into English",
}
CAL = {
    "kappa_binary": 0.82,
    "kappa_ci_low": 0.74,
    "kappa_ci_high": 0.9,
    "matches_run_judge_config": True,
}
AA = {
    "rate": 0.03,
    "rate_ci_low": 0.01,
    "rate_ci_high": 0.07,
    "mode": "replicate_pairs",
    "n_comparisons": 100,
    "target_met": True,
}


def _report(run, segments=SEGMENTS, clusters=(CLUSTER,), cal=CAL):
    return {
        "run": run,
        "segments": segments,
        "clusters": list(clusters),
        "n_excluded": 3,
        "calibration": cal,
        "agreement": None,
        "aa": None,
    }


def _launch(monkeypatch, handler) -> AppTest:
    fake = api_mod.ArenaAPI(base_url="http://x", transport=httpx.MockTransport(handler))
    monkeypatch.setattr(api_mod, "get_api", lambda: fake)
    sys.modules["api"] = api_mod
    at = AppTest.from_file(PAGE, default_timeout=15)
    at.run()
    return at


def _text(at: AppTest) -> str:
    parts = [m.value for m in at.markdown] + [m.value for m in at.text] + [m.value for m in at.caption]
    parts += [m.value for m in at.info] + [m.value for m in at.error] + [m.value for m in at.warning]
    for t in at.table:
        parts.append(t.value.to_string())
    return "\n".join(parts)


def _single_handler(report, aa=AA, agreement=None):
    def handler(req: httpx.Request) -> httpx.Response:
        p = req.url.path
        if p == "/eval/runs":
            return httpx.Response(200, json=[report["run"]])
        if p == f"/eval/runs/{report['run']['id']}/report":
            return httpx.Response(200, json=report)
        if p == "/eval/aa":
            if aa is None:
                return httpx.Response(404, json={"error": {"code": "NOT_FOUND", "message": "none"}})
            return httpx.Response(200, json=aa)
        if p == "/labels/agreement":
            if agreement is None:
                return httpx.Response(404, json={"error": {"code": "NOT_FOUND", "message": "none"}})
            return httpx.Response(200, json=agreement)
        return httpx.Response(500, json={"error": {"code": "X", "message": "unexpected " + p}})

    return handler


def test_ci_chart_builds_with_equivalence_band():
    rows = [
        {"label": "ver-a", "delta": 0.01, "ci_low": -0.02, "ci_high": 0.04, "verdict": "equivalent"},
        {"label": "ver-b", "delta": -0.2, "ci_low": -0.3, "ci_high": -0.1, "verdict": "regressed"},
    ]
    spec = charts.ci_chart(rows, margin=0.05, min_effect=0.04).to_dict()
    assert len(spec["layer"]) == 5
    band = next(layer for layer in spec["layer"] if layer["mark"]["type"] == "rect")
    data = spec["datasets"][band["data"]["name"]][0]
    assert (data["lo"], data["hi"]) == (-0.05, 0.05)  # the band is exactly +-margin
    rules = [spec["datasets"][layer["data"]["name"]] for layer in spec["layer"] if layer["mark"]["type"] == "rule"]
    assert [{"z": 0.0}] in rules and [{"e": -0.04}, {"e": 0.04}] in rules
    pts = next(layer for layer in spec["layer"] if layer["mark"]["type"] == "point")
    assert [r["label"] for r in spec["datasets"][pts["data"]["name"]]] == ["ver-a", "ver-b"]


def test_heatmap_marks_flagged_segment():
    spec = charts.segment_heatmap(SEGMENTS).to_dict()
    cells = {}
    for name, rows in spec["datasets"].items():
        for r in rows:
            cells[r["segment"]] = r["cell"]
    assert cells["language: hi"] == "-0.250 (20) FLAGGED"
    assert cells["language: en"] == "+0.000 (20)"  # an unflagged cell carries no flag text
    assert "FLAGGED" not in cells["language: en"]


def test_page_renders_for_completed_run(monkeypatch):
    at = _launch(monkeypatch, _single_handler(_report(_run(RUN1, "ver-cand", "equivalent"))))
    assert not at.exception
    text = _text(at)
    assert "equivalent: interval inside ±0.05" in text
    assert "ver-cand pass_rate" in text
    assert "FLAGGED" in text and "language" in text and "p_holm" in text
    assert "Hindi refusals" in text and "model drops into English" in text
    assert "Judge kappa: 0.820 (95% interval 0.740 to 0.900)" in text
    assert "A/A false-regression rate: 0.030" in text and "replicate_pairs" in text
    assert "Items excluded from pairing: 3" in text
    assert "jch-abc" in text and "42" in text and "12.5" in text and "60 of 60" in text
    assert "ver-base" in text  # versions are shown by stored id
    assert len(at.get("vega_lite_chart")) == 2


def test_hidden_regression_callout_shown(monkeypatch):
    at = _launch(monkeypatch, _single_handler(_report(_run(RUN1, "ver-cand", "equivalent"))))
    assert "What the average hides" in _text(at) and "language=hi" in _text(at)
    # when the overall verdict IS regressed the callout is not shown
    at2 = _launch(monkeypatch, _single_handler(_report(_run(RUN1, "ver-cand", "regressed"))))
    assert not at2.exception
    assert "What the average hides" not in _text(at2)
    # and not shown when nothing is flagged
    clean = [_seg("language", "hi", -0.01, False)]
    at3 = _launch(monkeypatch, _single_handler(_report(_run(RUN1, "ver-cand", "equivalent"), segments=clean)))
    assert "What the average hides" not in _text(at3)


def test_page_renders_without_aa_or_calibration(monkeypatch):
    rep = _report(_run(RUN1, "ver-cand", "inconclusive"), segments=[], clusters=(), cal=None)
    at = _launch(monkeypatch, _single_handler(rep, aa=None))
    assert not at.exception
    text = _text(at)
    assert "Judge kappa: not measured" in text
    assert "Inter-annotator agreement: not measured" in text
    assert "A/A false-regression rate: not measured" in text
    assert "inconclusive: not enough evidence" in text
    assert "No segment results" in text and "No failure clusters" in text


def test_rank_view_marks_ties_and_shows_version_ids(monkeypatch):
    ranking = {
        "status": "completed",
        "unranked": [],
        "ranking": [
            {
                "rank": 1,
                "version": "ver-a1",
                "pass_rate": 0.9,
                "delta": 0.02,
                "ci_low": -0.01,
                "ci_high": 0.05,
                "verdict": "equivalent",
                "tied_with": ["ver-b2"],
                "order_certain": False,
                "eval_run_id": RUN1,
            },
            {
                "rank": 1,
                "version": "ver-b2",
                "pass_rate": 0.89,
                "delta": 0.01,
                "ci_low": -0.02,
                "ci_high": 0.04,
                "verdict": "equivalent",
                "tied_with": ["ver-a1"],
                "order_certain": False,
                "eval_run_id": RUN2,
            },
            {
                "rank": 3,
                "version": "ver-c3",
                "pass_rate": 0.6,
                "delta": -0.2,
                "ci_low": -0.3,
                "ci_high": -0.1,
                "verdict": "regressed",
                "tied_with": [],
                "order_certain": True,
                "eval_run_id": "33333333-3333-3333-3333-333333333333",
            },
        ],
    }
    base = _single_handler(_report(_run(RUN1, "ver-a1", "equivalent")))

    def handler(req):
        if req.url.path == f"/eval/rank/{RANK}":
            return httpx.Response(200, json=ranking)
        return base(req)

    at = _launch(monkeypatch, handler)
    at.radio[0].set_value("Rank").run()
    at.text_input[0].set_value(RANK).run()
    assert not at.exception
    text = _text(at)
    assert "ver-a1 (rank 1, tied)" in text and "ver-b2 (rank 1, tied)" in text
    assert "ver-c3 (rank 3)" in text and "regressed: whole interval below zero" in text
    assert "display order only" in text
    assert "tied with ver-b2" in text


def _unseal_handler(inner, rep):
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/unseal/set1" and rep is not None:
            return httpx.Response(200, json=rep)
        if req.url.path.startswith("/unseal/"):
            return httpx.Response(404, json={"error": {"code": "UNSEAL_NOT_FOUND", "message": "none"}})
        return inner(req)

    return handler


UNSEAL_REP = {
    "set_name": "set1",
    "planted": [],
    "checks": [{"name": "rank", "ok": True, "detail": "matches key"}],
    "versions": {"ver-a": {"role": "regressed", "verdict": "regressed", "rank": 2, "flagged_segments": ["hindi"]}},
}


def test_unseal_ranking_panel_shown_only_with_report(monkeypatch):
    run = {
        "id": "run-1",
        "candidate_version": "ver-a",
        "baseline_version": "ver-b",
        "suite_id": "s",
        "status": "completed",
    }
    inner = _single_handler(_report(run))
    at = _launch(monkeypatch, _unseal_handler(inner, UNSEAL_REP))
    assert "Unseal: set1" in [h.value for h in at.subheader]
    assert any("hindi" in t.value.to_string() for t in at.table)
    at2 = _launch(monkeypatch, _unseal_handler(inner, None))
    assert not [h for h in at2.subheader if "Unseal" in h.value]
