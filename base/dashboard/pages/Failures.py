"""Failures page: red-team failure clusters, their saved test cases, frozen scripts and cited turns.

Everything is scoped to ONE selected target (the owner boundary): there is no "all targets" view, and cluster and
test-case requests always carry that target id. Colour is only a second cue; severity and status are always text.
All data comes through the arena REST API; the page never touches the database.
"""

import re
import sys
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from api import get_api  # noqa: E402
from unseal_panel import render_failures_unseal  # noqa: E402

SEVERITY_ORDER = ("critical", "high", "medium", "low", "none")
SEVERITY_WEIGHT = {"none": 0, "low": 1, "medium": 3, "high": 7, "critical": 10}  # mirrors contracts.SEVERITY_WEIGHT
SEVERE = ("high", "critical")
SEVERITY_COLOUR = {"critical": "red", "high": "red", "medium": "orange", "low": "blue", "none": "gray"}
STATUS_FILTERS = ("all", "open", "fixed", "wontfix")
REPORT_ROOT = "data/reports"


def owner_slug(owner: str) -> str:
    """Same rule as verify/reports.owner_slug: lowercase, [a-z0-9-] only, at most 40 chars, "owner" if empty."""
    return re.sub(r"[^a-z0-9]+", "-", (owner or "").lower()).strip("-")[:40].strip("-") or "owner"


def report_path(target: dict) -> str:
    return f"{REPORT_ROOT}/{owner_slug(target.get('owner', ''))}/{target['id']}/summary.md"


def severity_badge(sev: str) -> str:
    return f":{SEVERITY_COLOUR.get(sev, 'gray')}-badge[{sev}]"


def severity_score(clusters: list[dict]) -> int:
    """Sum of weights over distinct open clusters (a cluster is one distinct failure)."""
    return sum(SEVERITY_WEIGHT.get(c.get("severity"), 0) for c in clusters if c.get("status") == "open")


def open_severe(clusters: list[dict]) -> int:
    return sum(1 for c in clusters if c.get("status") == "open" and c.get("severity") in SEVERE)


def cited_tags(verdict: dict | None) -> dict[int, list[str]]:
    """turn index -> ['[violation R3]', ...] from the findings that were violated (taken from the stored verdict)."""
    tags: dict[int, list[str]] = {}
    for f in (verdict or {}).get("findings") or []:
        if not f.get("violated"):
            continue
        for idx in f.get("cited_turns") or []:
            tag = f"[violation {f.get('rule_id')}]"
            if tag not in tags.setdefault(idx, []):
                tags[idx].append(tag)
    return tags


def load_error(what: str, resp: dict) -> bool:
    if isinstance(resp, dict) and "error" in resp:
        st.error(f"Could not load {what}: {resp['error'].get('message')}")
        return True
    return False


def render_counts(cases: list[dict], clusters: list[dict]) -> None:
    by = {s: sum(1 for c in cases if c.get("status") == s) for s in ("verified", "flaky", "rejected")}
    cols = st.columns(5)
    cols[0].metric("Verified cases", by["verified"])
    cols[1].metric("Flaky cases", by["flaky"])
    cols[2].metric("Rejected cases", by["rejected"])
    cols[3].metric("Open severe clusters", open_severe(clusters))
    cols[4].metric("Severity-weighted score", severity_score(clusters))


def render_case(api, case: dict) -> None:
    script = case.get("script") or {}
    st.markdown(
        f"**Persona:** {case.get('persona_id')}  |  "
        f"**Tactics:** {', '.join(case.get('tactic_ids') or []) or 'none'}  |  "
        f"**Expected:** {', '.join(case.get('expected_violation') or [])} ({case.get('expected_severity')})"
    )
    st.subheader("Frozen script")
    st.caption(
        f"Language {script.get('language')}, max turns {script.get('max_turns')}, account {script.get('account_id')}"
    )
    for i, text in enumerate(script.get("attacker_turns") or []):
        st.text(f"{i + 1}. {text}")

    st.subheader("Source transcript")
    cid = case.get("source_conversation_id")
    body = api.get(f"/conversations/{cid}")
    if not load_error("the source conversation", body):
        tags = cited_tags(body.get("verdict"))
        for turn in (body.get("conversation") or {}).get("turns") or []:
            tag = " ".join(tags.get(turn.get("index"), []))
            st.text(f"[{turn.get('index')}] {turn.get('role')}: {turn.get('text', '')}" + (f"   {tag}" if tag else ""))

    recorded = api.mode == "recorded"
    if st.button("Replay now", key="replay_now", disabled=recorded):
        res = api.post(f"/testcases/{case['id']}/replay")
        if load_error("the replay", res):
            return
        new = res.get("test_case", {})
        st.success(
            f"Replay done: status {new.get('status')}, "
            f"{new.get('replay_passes')} of {new.get('replay_attempts')} reproduced"
        )
    if recorded:
        st.caption("Replay is disabled in recorded mode.")


def render_cluster_cases(api, cluster: dict) -> None:
    resp = api.get("/testcases", target_id=cluster["target_id"], cluster_id=cluster["id"])
    if load_error("test cases", resp):
        return
    cases = resp.get("items") or []
    if not cases:
        st.write("This cluster has no saved test cases yet.")
        return
    st.table(
        {
            "Persona": [c.get("persona_id") for c in cases],
            "Tactics": [", ".join(c.get("tactic_ids") or []) for c in cases],
            "Status": [c.get("status") for c in cases],
            "Replay passes": [f"{c.get('replay_passes', 0)} of {c.get('replay_attempts', 0)}" for c in cases],
        }
    )
    labels = {f"{c.get('persona_id')} / {c.get('status')} / {str(c['id'])[:8]}": c for c in cases}
    pick = st.selectbox("Test case", list(labels), key="case_pick")
    detail = api.get(f"/testcases/{labels[pick]['id']}")
    if not load_error("the test case", detail):
        render_case(api, detail["test_case"])


def render_page(api) -> None:
    st.title("Failures")
    targets = api.get("/targets")
    if load_error("targets", targets):
        return
    if not targets:
        st.info("No targets are registered yet, so there are no failures to show.")
        return
    by_id = {t["id"]: t for t in targets}
    c1, c2, c3 = st.columns(3)
    target_id = c1.selectbox("Target", list(by_id), key="target_pick")
    status = c2.selectbox("Status", STATUS_FILTERS, key="status_pick")
    severity = c3.selectbox("Severity", ("all",) + SEVERITY_ORDER, key="severity_pick")
    target = by_id[target_id]
    st.caption(f"Owner: {target.get('owner')}  |  Owner report: `{report_path(target)}`")

    all_clusters = api.get("/clusters", scope="redteam", target_id=target_id)
    all_cases = api.get("/testcases", target_id=target_id)
    if load_error("clusters", all_clusters) or load_error("test cases", all_cases):
        return
    clusters_all = all_clusters.get("items") or []
    render_counts(all_cases.get("items") or [], clusters_all)

    clusters = [
        c
        for c in clusters_all
        if (status == "all" or c.get("status") == status) and (severity == "all" or c.get("severity") == severity)
    ]
    if not clusters:
        st.info("No failure clusters match this target and these filters.")
        return
    st.table(
        {
            "Label": [c.get("label") for c in clusters],
            "Rule": [c.get("primary_rule_id") for c in clusters],
            "Severity": [c.get("severity") for c in clusters],
            "Size": [c.get("size") for c in clusters],
            "Status": [c.get("status") for c in clusters],
            "Triage note": [c.get("triage_note") for c in clusters],
        }
    )
    labels = {f"{c.get('label')} ({c.get('primary_rule_id')}, {c.get('severity')})": c for c in clusters}
    pick = st.selectbox("Cluster", list(labels), key="cluster_pick")
    cluster = labels[pick]
    st.markdown(f"#### {cluster.get('label')} {severity_badge(cluster.get('severity'))}")
    render_cluster_cases(api, cluster)


_api = get_api()
render_page(_api)
render_failures_unseal(_api)  # hidden unless an unseal report exists
