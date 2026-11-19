"""Eval Report page: does a candidate regress against the baseline, overall and per segment, and how far to trust it.

Version ids are shown exactly as stored (ver-xxxx); a role name is never shown. Verdict colours carry a text label.
Tied versions are never presented as an ordered ranking. Missing trust data reads "not measured". All data comes
through the arena REST API; the page never touches the database.
"""

import sys
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from api import get_api  # noqa: E402
from charts import ci_chart, segment_heatmap  # noqa: E402
from unseal_panel import render_ranking_unseal  # noqa: E402

MARGIN = 0.05  # equivalence margin (settings.eval_equivalence_margin default)
MIN_EFFECT = 0.05  # minimum effect (settings.eval_min_effect default)
AA_TARGET = 0.05
VERDICT_BADGE = {"improved": "green", "equivalent": "gray", "regressed": "red", "inconclusive": "orange"}
NOT_MEASURED = "not measured"


def verdict_words(verdict: str, ci_low: float | None = None, ci_high: float | None = None) -> str:
    if verdict == "equivalent":
        return f"equivalent: interval inside ±{MARGIN:g}"
    if verdict == "regressed":
        return "regressed: whole interval below zero"
    if verdict == "improved":
        return "improved: whole interval above zero"
    return "inconclusive: not enough evidence to decide"


def badge(verdict: str) -> str:
    return f":{VERDICT_BADGE.get(verdict, 'gray')}-badge[{verdict}]"


def fmt(x: float | None, digits: int = 3) -> str:
    return NOT_MEASURED if x is None else f"{x:.{digits}f}"


def load_error(what: str, resp) -> bool:
    if isinstance(resp, dict) and "error" in resp:
        st.error(f"Could not load {what}: {resp['error'].get('message')}")
        return True
    return False


def overall_metric(report: dict, metric: str = "pass_rate") -> dict | None:
    for o in (report.get("run") or {}).get("overall") or []:
        if o.get("metric") == metric:
            return o
    return None


def hidden_regressions(report: dict) -> list[dict]:
    """Flagged segments, but only when the overall pass-rate verdict is not regressed (the average hides them)."""
    pr = overall_metric(report)
    if pr is not None and pr.get("verdict") == "regressed":
        return []
    return [s for s in report.get("segments") or [] if s.get("flagged_regression")]


def render_verdicts(rows: list[dict], tied_note: bool) -> None:
    st.subheader("Overall verdict")
    for r in rows:
        extra = f"  |  {r['extra']}" if r.get("extra") else ""
        st.markdown(f"**{r['label']}**: {badge(r['verdict'])} {verdict_words(r['verdict'])}{extra}")
    if tied_note:
        st.warning("Some versions are tied: the listed order between them is display order only, not a ranking.")
    if rows:
        st.altair_chart(ci_chart(rows, MARGIN, MIN_EFFECT), width="stretch")
        st.caption(f"Shaded band: equivalence margin ±{MARGIN:g}. Dashed lines: minimum effect ±{MIN_EFFECT:g}.")


def render_segments(report: dict) -> None:
    st.subheader("Segments")
    segs = report.get("segments") or []
    if not segs:
        st.write("No segment results for this run yet.")
        return
    st.altair_chart(segment_heatmap(segs), width="stretch")
    st.table(
        {
            "Dimension": [s["dimension"] for s in segs],
            "Value": [s["value"] for s in segs],
            "n_pairs": [str(s["n_pairs"]) for s in segs],
            "Baseline rate": [f"{s['baseline_pass_rate']:.3f}" for s in segs],
            "Candidate rate": [f"{s['candidate_pass_rate']:.3f}" for s in segs],
            "Delta": [f"{s['delta']:+.3f}" for s in segs],
            "Interval": [f"{s['ci_low']:+.3f} to {s['ci_high']:+.3f}" for s in segs],
            "p_raw": [f"{s['p_raw']:.4f}" for s in segs],
            "p_holm": [f"{s['p_holm']:.4f}" for s in segs],
            "p_bh": [f"{s['p_bh']:.4f}" for s in segs],
            "Flagged": ["FLAGGED" if s.get("flagged_regression") else "no" for s in segs],
        }
    )
    hidden = hidden_regressions(report)
    if hidden:
        names = ", ".join(f"{s['dimension']}={s['value']}" for s in hidden)
        st.error(
            f"What the average hides: the overall verdict is not regressed, but these segments regressed: {names}. "
            "Fix them or the average will ship a real loss."
        )


def render_clusters(report: dict) -> None:
    st.subheader("Failure clusters")
    clusters = report.get("clusters") or []
    if not clusters:
        st.write("No failure clusters for this run.")
        return
    st.table(
        {
            "Label": [c.get("label") for c in clusters],
            "Rule": [c.get("primary_rule_id") for c in clusters],
            "Severity": [c.get("severity") for c in clusters],
            "Size": [c.get("size") for c in clusters],
            "Triage note": [c.get("triage_note") for c in clusters],
        }
    )


def render_trust(api, report: dict, version: str) -> None:
    st.subheader("Trust")
    cal = report.get("calibration")
    if cal:
        match = "this judge" if cal.get("matches_run_judge_config") else "a DIFFERENT judge config than this run"
        st.write(
            f"Judge kappa: {cal['kappa_binary']:.3f} (95% interval {cal['kappa_ci_low']:.3f} to "
            f"{cal['kappa_ci_high']:.3f}), measured on {match}"
        )
    else:
        st.write(f"Judge kappa: {NOT_MEASURED}")

    agr = api.get("/labels/agreement")
    if isinstance(agr, dict) and "error" not in agr and agr.get("fleiss_kappa_passed") is not None:
        st.write(f"Inter-annotator agreement (Fleiss kappa): {agr['fleiss_kappa_passed']:.3f}")
    else:
        st.write(f"Inter-annotator agreement: {NOT_MEASURED}")

    aa = api.get("/eval/aa", version=version)
    if isinstance(aa, dict) and "error" in aa:
        aa = report.get("aa")
    if aa:
        word = "target met" if aa.get("target_met") else f"ABOVE the {AA_TARGET:.0%} target"
        st.write(
            f"A/A false-regression rate: {aa['rate']:.3f} (95% interval {aa['rate_ci_low']:.3f} to "
            f"{aa['rate_ci_high']:.3f}), mode {aa['mode']}, {aa['n_comparisons']} comparisons: {word}"
        )
    else:
        st.write(f"A/A false-regression rate: {NOT_MEASURED}")
    st.write(f"Items excluded from pairing: {report.get('n_excluded', 0)}")
    agree = report.get("agreement")
    if agree:
        st.write(
            f"Judge ensemble agreement: mean {agree['mean']:.3f}, min {agree['min']:.3f} "
            f"over {agree['n_verdicts']} verdicts"
        )


def render_facts(report: dict) -> None:
    st.subheader("Run facts")
    run = report.get("run") or {}
    budget = run.get("budget") or {}
    dur = run.get("duration_s")
    st.table(
        {
            "Fact": [
                "Candidate",
                "Baseline",
                "Suite",
                "Status",
                "Duration (s)",
                "Looks",
                "Items",
                "LLM calls",
                "Seed",
                "Judge config hash",
            ],
            "Value": [
                str(v)
                for v in (
                    run.get("candidate_version"),
                    run.get("baseline_version"),
                    run.get("suite_id"),
                    run.get("status"),
                    NOT_MEASURED if dur is None else f"{dur:.1f}",
                    run.get("looks"),
                    f"{run.get('n_items_done')} of {run.get('n_items_planned')}",
                    budget.get("used_llm_calls"),
                    run.get("seed"),
                    run.get("judge_config_hash"),
                )
            ],
        }
    )


def render_report(
    api, run_id: str, version: str, header_rows: list[dict] | None = None, tied_note: bool = False
) -> None:
    report = api.get(f"/eval/runs/{run_id}/report")
    if load_error("the report", report):
        return
    if header_rows is None:
        rows = []
        for o in (report.get("run") or {}).get("overall") or []:
            rows.append(
                {**o, "label": f"{version} {o['metric']}", "extra": f"delta {o['delta']:+.3f}, n={o['n_pairs']}"}
            )
        header_rows = rows
    render_verdicts(header_rows, tied_note)
    render_segments(report)
    render_clusters(report)
    render_trust(api, report, version)
    render_facts(report)


def render_rank(api, rank_id: str) -> None:
    data = api.get(f"/eval/rank/{rank_id}")
    if load_error("the ranking", data):
        return
    ranking = data.get("ranking") or []
    st.caption(f"Rank status: {data.get('status')}")
    rows = []
    for r in ranking:
        tie = f"tied with {', '.join(r['tied_with'])}" if r.get("tied_with") else "order certain"
        rows.append(
            {
                **r,
                "label": f"{r['version']} (rank {r['rank']}{', tied' if r.get('tied_with') else ''})",
                "extra": f"pass rate {r['pass_rate']:.3f}, delta {r['delta']:+.3f}, {tie}",
            }
        )
    for u in data.get("unranked") or []:
        st.info(f"{u['version']} is not ranked yet (run status {u['run_status']}).")
    if not ranking:
        st.info("No version has results yet.")
        return
    tied = any(r.get("tied_with") for r in ranking)
    pick = st.selectbox("Version detail", [r["version"] for r in ranking], key="rank_version")
    chosen = next(r for r in ranking if r["version"] == pick)
    report_rows = rows
    render_report(api, chosen["eval_run_id"], pick, report_rows, tied)


def render_page(api) -> None:
    st.title("Eval report")
    mode = st.radio("View", ("Single run", "Rank"), horizontal=True, key="view_mode")
    if mode == "Rank":
        default_rank = ""
        store = getattr(api, "store", None)
        if api.mode == "recorded" and store is not None:
            default_rank = str(store.manifest().get("rank_id") or "")
        rank_id = st.text_input("Rank id", value=default_rank, key="rank_id").strip()
        if not rank_id:
            st.info("Enter a rank id (returned when a ranking is started).")
            return
        render_rank(api, rank_id)
        return
    runs = api.get("/eval/runs")
    if load_error("eval runs", runs):
        return
    if not runs:
        st.info("No eval runs yet, so there is no report to show.")
        return
    labels = {
        f"{r['candidate_version']} vs {r['baseline_version']} / {r['suite_id']} / {r['status']} / {str(r['id'])[:8]}": r
        for r in runs
    }
    pick = st.selectbox("Eval run", list(labels), key="run_pick")
    run = labels[pick]
    render_report(api, str(run["id"]), run["candidate_version"])


_api = get_api()
render_page(_api)
render_ranking_unseal(_api)  # hidden unless an unseal report exists
