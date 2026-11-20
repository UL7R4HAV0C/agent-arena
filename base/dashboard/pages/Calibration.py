"""Calibration page: judge-vs-human agreement on the holdout split. Read-only; it never starts a calibration run.

Colour is only a second cue: every status also carries a text label. Per-item holdout labels are never shown.
"""

import sys
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from api import get_api  # noqa: E402

MIN_KAPPA = 0.7
CALIBRATE_CMD = 'make calibrate ARGS="--split holdout"'
CONFUSION_KEYS = (
    ("human_pass__judge_pass", "human_pass__judge_fail", "human_pass__judge_needs_review"),
    ("human_fail__judge_pass", "human_fail__judge_fail", "human_fail__judge_needs_review"),
)


def kappa_status(kappa: float, ci_low: float) -> tuple[str, str]:
    """(text label, colour). Passes only when the whole interval is at or above the 0.7 line."""
    if ci_low >= MIN_KAPPA:
        return "PASS: interval above 0.7", "green"
    if kappa >= MIN_KAPPA:
        return "WARN: kappa above 0.7 but interval crosses the line", "orange"
    return "FAIL: kappa below 0.7", "red"


def fmt(x: float | None) -> str:
    return "n/a" if x is None else f"{x:.3f}"


def render_config_state(rep: dict | None, cfg: dict) -> None:
    """Frozen / stale from GET /judge/config. Stale = the current judge config differs from the reported one."""
    if "error" in cfg:
        st.write("Current judge config: unknown (could not load)")
        return
    frozen = "yes" if cfg.get("frozen") else "no"
    calibrated = "yes" if cfg.get("calibrated") else "no"
    st.markdown(
        f"**Current judge config:** `{cfg.get('judge_config_hash')}`  |  **Frozen:** {frozen}  |  "
        f"**Calibrated:** {calibrated}"
    )
    if rep is not None and rep.get("judge_config_hash") != cfg.get("judge_config_hash"):
        st.warning("STALE: the report was made for a different judge config than the current one.")


def render_report(rep: dict) -> None:
    st.markdown(f"**Judge config hash:** `{rep.get('judge_config_hash')}`")
    st.markdown(f"**Holdout size:** {rep.get('n')}")
    if rep.get("forced"):
        st.warning("FORCED RUN: this holdout run was forced, so the number is not a clean first-look result.")

    label, colour = kappa_status(rep["kappa_binary"], rep["kappa_ci_low"])
    st.subheader("Agreement with humans")
    st.markdown(f":{colour}-badge[{label}]")
    c1, c2, c3 = st.columns(3)
    c1.metric("Kappa (binary)", fmt(rep["kappa_binary"]))
    c2.metric("95% interval", f"{fmt(rep['kappa_ci_low'])} to {fmt(rep['kappa_ci_high'])}")
    c3.metric("Weighted kappa (quality)", fmt(rep.get("kappa_weighted")))
    st.caption(f"Threshold line: kappa {MIN_KAPPA}. Needs review: {rep.get('n_needs_review', 0)}")

    st.subheader("Confusion table")
    conf = rep.get("confusion") or {}
    st.table(
        {
            "": ["Human: pass", "Human: fail"],
            "Judge: pass": [conf.get(r[0], 0) for r in CONFUSION_KEYS],
            "Judge: fail": [conf.get(r[1], 0) for r in CONFUSION_KEYS],
            "Judge: needs_review": [conf.get(r[2], 0) for r in CONFUSION_KEYS],
        }
    )

    st.subheader("Per language")
    per = rep.get("per_language") or {}
    if per:
        st.table(
            {
                "Language": list(per),
                "n": [v.get("n") for v in per.values()],
                "Kappa": [fmt(v.get("kappa")) for v in per.values()],
                "Agreement": [fmt(v.get("agreement")) for v in per.values()],
                "Needs review": [v.get("n_needs_review", 0) for v in per.values()],
            }
        )
    else:
        st.write("No per-language data.")


def render_agreement(agr: dict) -> None:
    st.subheader("Inter-annotator agreement")
    if "error" in agr:
        st.error(f"Could not load agreement: {agr['error'].get('message')}")
        return
    st.write(f"Shared conversations labelled by everyone: {agr.get('n_shared_complete', 0)}")
    fk = agr.get("fleiss_kappa_passed")
    if fk is None:
        st.write("Fleiss kappa: not available yet")
    else:
        word = "PASS" if agr.get("fleiss_kappa_passed", 0) >= 0.6 else "FAIL"
        st.write(f"Fleiss kappa (pass/fail): {fk:.3f}  [{word}, threshold 0.6]")
    for pair, k in (agr.get("pairwise_cohen") or {}).items():
        st.write(f"Cohen kappa {pair}: {k:.3f}")
    if agr.get("mean_abs_quality_diff") is not None:
        st.write(f"Mean absolute quality difference: {agr['mean_abs_quality_diff']:.2f}")


def render_page(api) -> None:
    st.title("Judge calibration")
    rep = api.get("/calibration")
    if isinstance(rep, dict) and rep.get("status") == "none":  # 200 {"status": "none"} until a holdout run exists
        rep = {"error": {"status": 404, "code": "NOT_FOUND", "message": rep.get("reason", "")}}
    render_config_state(None if "error" in rep else rep, api.get("/judge/config"))
    if "error" in rep:
        err = rep["error"]
        if err.get("status") == 404:
            st.error("Judge not calibrated: the gate will fail")
            st.write("Run the holdout calibration once from the terminal:")
            st.code(CALIBRATE_CMD, language="bash")
        else:
            st.error(f"Could not load calibration: {err.get('message')}")
    else:
        render_report(rep)
    render_agreement(api.get("/labels/agreement"))


render_page(get_api())
