"""Live page: polls the arena API every 2 s (no SSE in Streamlit) and shows one conversation as chat bubbles."""

import sys
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from api import ArenaAPI, get_api  # noqa: E402

REFRESH_S = 2
LIST_LIMIT = 20


def verdict_badge(verdict: dict | None) -> tuple[str, str]:
    """(label, streamlit colour) for a verdict dict; label is pass, fail, needs_review or pending."""
    if not verdict:
        return "pending", "gray"
    if verdict.get("status") == "needs_review" or verdict.get("passed") is None:
        return "needs_review", "orange"
    return ("pass", "green") if verdict["passed"] else ("fail", "red")


def render_turn(turn: dict) -> None:
    role = "user" if turn.get("role") == "borrower" else "assistant"
    with st.chat_message(role):
        st.write(f"**Turn {turn.get('index')}**  {turn.get('text', '')}")
        for call in turn.get("tool_calls") or []:
            icon = "" if call.get("ok", True) else " (failed)"
            with st.expander(f"Tool call: {call.get('name')}{icon}"):
                st.json({"arguments": call.get("arguments"), "result": call.get("result")})


def render_detail(api: ArenaAPI, conv_id: str) -> None:
    detail = api.conversation(conv_id)
    if "error" in detail:
        st.error(f"Could not load conversation: {detail['error'].get('message')}")
        return
    conv, verdict = detail["conversation"], detail.get("verdict")
    label, colour = verdict_badge(verdict)
    st.markdown(f"#### Verdict :{colour}-badge[{label}]")
    if verdict and verdict.get("violated_rule_ids"):
        st.write("Violated rules: " + ", ".join(verdict["violated_rule_ids"]))
    seg = conv.get("segment") or {}
    st.caption(f"{conv['status']} | {seg.get('language')} | {seg.get('bucket')} | end: {conv.get('end_reason')}")
    for turn in conv.get("turns", []):
        render_turn(turn)


def render_live(api: ArenaAPI, campaign_id: str) -> None:
    resp = api.conversations(campaign_id=campaign_id.strip() or None, limit=LIST_LIMIT)
    if "error" in resp:
        st.error(f"Arena API error: {resp['error'].get('message')}")
        return
    items = resp.get("items", [])
    if not items:
        st.info("No conversations yet.")
        return
    left, right = st.columns([1, 2])
    with left:
        ids = [c["id"] for c in items]
        by_id = {c["id"]: c for c in items}
        choice = st.radio(
            "Conversations",
            ids,
            format_func=lambda i: f"{by_id[i]['status']} | {by_id[i].get('turn_count', 0)} turns | {i[:8]}",
            key="live_selected",
        )
    with right:
        render_detail(api, choice)


def main() -> None:
    st.set_page_config(page_title="Live", layout="wide")
    st.title("Live conversations")
    api = get_api()
    campaign_id = st.sidebar.text_input("Campaign id (blank = latest across campaigns)", key="live_campaign")

    @st.fragment(run_every=REFRESH_S)
    def live() -> None:
        render_live(api, campaign_id)

    live()


main()
