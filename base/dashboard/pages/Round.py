"""Round page: one agent talked to every persona once; the per-persona table and the before/after regression.

Data: GET /conversations (latest attack campaign), GET /rounds/{id}, GET /rounds/{id}/regression?version_id=.
All data comes through the arena REST API; the page never touches the database.
"""

import sys
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from api import get_api  # noqa: E402

OUTCOME_COLOUR = {"passed": "green", "failed": "red", "review": "orange"}
CAPTION = "One agent talked to each persona once; each row is one full conversation, judged after it ended."
SUMMARY_KEYS = (
    ("fixed", "Fixed"),
    ("still_failing", "Still failing"),
    ("guard_ok", "Guard ok"),
    ("newly_broken", "Newly broken"),
)


def load_error(what: str, resp) -> bool:
    if isinstance(resp, dict) and "error" in resp:
        st.error(f"Could not load {what}: {resp['error'].get('message') or resp['error'].get('code')}")
        return True
    return False


def outcome_text(outcome: str | None) -> str:
    return f":{OUTCOME_COLOUR.get(outcome or '', 'gray')}[{(outcome or 'unknown').upper()}]"


def round_counts(rows: list[dict]) -> dict[str, int]:
    return {
        "transcripts": len(rows),
        "failed": sum(1 for r in rows if r.get("outcome") == "failed"),
        "passed": sum(1 for r in rows if r.get("outcome") == "passed"),
        "review": sum(1 for r in rows if r.get("outcome") == "review"),
    }


def latest_campaign_id(api) -> str:
    resp = api.get("/conversations", kind="attack", limit=1)
    items = resp.get("items") if isinstance(resp, dict) else None
    return str(items[0].get("campaign_id") or "") if items else ""


def render_round(rows: list[dict]) -> None:
    counts = round_counts(rows)
    cols = st.columns(4)
    for col, (name, n) in zip(cols, counts.items(), strict=True):
        col.metric(name.capitalize(), n)
    st.caption(CAPTION)
    st.table(
        {
            "Persona": [r.get("persona_id") for r in rows],
            "Outcome": [outcome_text(r.get("outcome")) for r in rows],
            "Severity": [r.get("severity") or "-" for r in rows],
            "Rules broken": [", ".join(r.get("violated_rule_ids") or []) or "-" for r in rows],
            "Verified": ["yes" if r.get("verified") else "no" for r in rows],
        }
    )


def render_regression(api, campaign_id: str) -> None:
    st.subheader("Persona regression")
    versions = api.get("/versions")
    if load_error("versions", versions):
        return
    ids = [v["id"] for v in versions or [] if isinstance(v, dict) and "id" in v]
    if not ids:
        st.info("No agent versions are registered yet.")
        return
    version = st.selectbox("Candidate version", ids, key="round_version")
    resp = api.get(f"/rounds/{campaign_id}/regression", version_id=version)
    err = resp.get("error") if isinstance(resp, dict) else None
    if err and (err.get("status") == 404 or err.get("code") in ("NOT_FOUND", "NOT_RECORDED")):
        st.info(f"Version {version} has not been run against this round yet.")
        return
    if load_error("the regression", resp):
        return
    summary = resp.get("summary") or {}
    for col, (key, label) in zip(st.columns(4), SUMMARY_KEYS, strict=True):
        col.metric(label, summary.get(key, 0))
    table = resp.get("table") or []
    st.table(
        {
            "Persona": [r.get("persona_id") for r in table],
            "Before": [r.get("before") for r in table],
            "After": [r.get("after") for r in table],
            "Kind": [r.get("kind") for r in table],
        }
    )


def render_page(api) -> None:
    st.title("Round")
    default = latest_campaign_id(api)
    campaign_id = st.sidebar.text_input("Campaign id (blank = latest attack campaign)", key="round_campaign").strip()
    campaign_id = campaign_id or default
    if not campaign_id:
        st.info("No attack campaign exists yet. Run a campaign, then freeze it as a round.")
        return
    st.caption(f"Campaign {campaign_id}")
    rows = api.get(f"/rounds/{campaign_id}")
    if load_error("the round", rows):
        return
    if not rows:
        st.info("This campaign has no frozen round scripts.")
        return
    render_round(rows)
    render_regression(api, campaign_id)


render_page(get_api())
