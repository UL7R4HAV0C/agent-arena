"""Gate page: the promotion decision for one version, the reasons behind it, a run button, history and promote.

Status is always large text (colour is only a second cue). Promote appears only for a stored PASS and never in
recorded mode. All data comes through the arena REST API; the page never touches the database.
"""

import re
import sys
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from api import get_api  # noqa: E402

STATUS_COLOUR = {"pass": "green", "fail": "red", "inconclusive": "orange"}
CI_COMMAND = "python -m agentbase.arena.cli gate --version {version} --run-eval"
CI_EXIT_CODES = "Exit codes: 0 = pass, 1 = fail, 2 = inconclusive, 3 = error."
UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
LINK_HINT = {
    "OPEN_SEVERE_CLUSTER": "Failures page, cluster",
    "SAVED_CASE_REGRESSED": "Failures page, test case",
    "SEGMENT_REGRESSION": "Eval Report page, segment table",
    "OVERALL_REGRESSION": "Eval Report page, overall comparison",
    "EVAL_INCOMPLETE": "Eval Report page, run status",
    "JUDGE_UNCALIBRATED": "Calibration page",
}
WHAT_DECIDES = (
    "More evaluation items narrow the confidence intervals, and a larger budget lets the run finish and cover the "
    "undecided segments. Run the gate again after a bigger evaluation run."
)


def load_error(what: str, resp) -> bool:
    if isinstance(resp, dict) and "error" in resp:
        st.error(f"Could not load {what}: {resp['error'].get('message') or resp['error'].get('code')}")
        return True
    return False


def status_text(status: str) -> str:
    return f":{STATUS_COLOUR.get(status, 'gray')}[{(status or 'unknown').upper()}]"


def reason_ids(detail: str) -> list[str]:
    return UUID_RE.findall(detail or "")


def undecided_reasons(reasons: list[dict]) -> list[dict]:
    return [r for r in reasons if r.get("code") == "EVAL_INCOMPLETE"]


def render_cluster_example(api, cluster: dict) -> None:
    st.markdown(
        f"**{cluster.get('label')}**  |  severity: {cluster.get('severity')}  |  rule {cluster.get('primary_rule_id')}"
    )
    st.write(cluster.get("triage_note") or "")
    cid = cluster.get("representative_conversation_id")
    body = api.get(f"/conversations/{cid}")
    if load_error("the example exchange", body):
        return
    st.caption("Example exchange")
    for turn in (body.get("conversation") or {}).get("turns") or []:
        st.text(f"[{turn.get('index')}] {turn.get('role')}: {turn.get('text', '')}")


def render_reasons(api, gate: dict, clusters_by_id: dict) -> None:
    reasons = gate.get("reasons") or []
    if not reasons:
        st.write("No blocking reasons were recorded.")
        return
    for r in reasons:
        code = r.get("code")
        st.markdown(f"- **{code}**: {r.get('detail')}  \n  _Where to look: {LINK_HINT.get(code, 'Eval Report page')}_")
        if code == "OPEN_SEVERE_CLUSTER":
            for uid in reason_ids(r.get("detail")):
                cluster = clusters_by_id.get(uid.lower())
                if cluster:
                    render_cluster_example(api, cluster)
    seg = gate.get("segment_regressions") or []
    if seg:
        st.subheader("Segment regressions")
        st.table(
            {
                "Dimension": [s.get("dimension") for s in seg],
                "Segment": [s.get("value") for s in seg],
                "Pairs": [s.get("n_pairs") for s in seg],
                "Baseline pass rate": [s.get("baseline_pass_rate") for s in seg],
                "Candidate pass rate": [s.get("candidate_pass_rate") for s in seg],
                "Delta": [s.get("delta") for s in seg],
            }
        )


def render_inconclusive(gate: dict) -> None:
    st.warning("The gate could not decide: the evidence is not enough to pass or fail this version.")
    st.markdown("**Undecided:**")
    items = undecided_reasons(gate.get("reasons") or [])
    for r in items or [{"detail": "see the reasons list"}]:
        st.markdown(f"- {r.get('detail')}")
    st.markdown(f"**What would decide it:** {WHAT_DECIDES}")


def render_history(rows: list[dict]) -> None:
    st.subheader("Gate history")
    if not rows:
        st.write("No gate decisions have been stored for this version yet.")
        return
    st.table(
        {
            "Decided at": [r.get("decided_at") for r in rows],
            "Status": [(r.get("status") or "").upper() for r in rows],
            "Baseline": [r.get("baseline_version") for r in rows],
            "Reasons": [len(r.get("reasons") or []) for r in rows],
            "Eval run": [str(r.get("eval_run_id"))[:8] for r in rows],
        }
    )


def render_readiness(api, version: str, recorded: bool) -> None:
    st.subheader("Readiness")
    resp = api.get(f"/readiness/{version}")
    if load_error("readiness", resp):
        return
    ready = bool(resp.get("ready"))
    st.markdown(f"## {':green[READY]' if ready else ':red[NOT READY]'}")
    for c in resp.get("checks") or []:
        st.markdown(f"- {'✅' if c.get('ok') else '❌'} **{c.get('name')}**: {c.get('detail')}")
    by = st.text_input("Signed off by", key="signoff_by").strip()
    if st.button("Human sign-off", key="signoff", disabled=recorded):
        if not by:
            st.error("Enter your name before signing off.")
        else:
            res = api.post(f"/readiness/{version}/signoff", json={"by": by})
            if not load_error("the sign-off", res):
                st.success(f"Sign-off recorded by {by}.")
    if recorded:
        st.caption("Sign-off is disabled in recorded mode.")


def render_page(api) -> None:
    st.title("Gate")
    versions = api.get("/versions")
    if load_error("versions", versions):
        return
    if not versions:
        st.info("No agent versions are registered yet, so there is no gate to show.")
        return
    by_id = {v["id"]: v for v in versions}
    version = st.selectbox("Version", list(by_id), key="version_pick")
    recorded = api.mode == "recorded"

    if st.button("Run gate", key="run_gate", disabled=recorded):
        res = api.post("/gate", json={"version": version})
        if load_error("the gate run", res):
            return
        st.success(f"Gate decided: {(res.get('status') or '').upper()}")
    if recorded:
        st.caption("Running the gate is disabled in recorded mode.")

    render_readiness(api, version, recorded)

    history = api.get("/gate", version=version)
    if load_error("gate history", history):
        return
    history = sorted(history or [], key=lambda r: r.get("decided_at") or "", reverse=True)
    if not history:
        st.info("This version has no stored gate decision. Press Run gate to make one.")
        st.caption(f"CI command: `{CI_COMMAND.format(version=version)}`  {CI_EXIT_CODES}")
        return
    gate = history[0]
    status = gate.get("status")
    st.markdown(f"# {status_text(status)}")
    st.caption(f"Version {gate.get('version')} against baseline {gate.get('baseline_version')}")

    clusters_by_id: dict = {}
    if gate.get("open_severe_clusters"):
        resp = api.get("/clusters", target_id=by_id[version].get("target_id"), status="open")
        if not load_error("clusters", resp):
            clusters_by_id = {str(c["id"]).lower(): c for c in resp.get("items") or []}
    st.subheader("Reasons")
    render_reasons(api, gate, clusters_by_id)
    if status == "inconclusive":
        render_inconclusive(gate)

    if status == "pass" and not recorded:
        if st.button("Promote", key="promote"):
            res = api.post(f"/versions/{version}/promote", json={"gate_result_id": gate["id"]})
            if not load_error("the promotion", res):
                st.success(f"Version {version} promoted.")

    render_history(history)
    st.subheader("CI")
    st.code(CI_COMMAND.format(version=version), language="bash")
    st.caption(CI_EXIT_CODES)


render_page(get_api())
