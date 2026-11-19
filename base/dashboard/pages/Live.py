"""Live page: polls the arena API every 2 s (no SSE in Streamlit) and shows one conversation as chat bubbles."""

import sys
import time
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from api import ArenaAPI, get_api  # noqa: E402

REFRESH_S = 2
LIST_LIMIT = 20
PLAY_DELAY_S = 1.5  # recorded mode: gap between revealed turns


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


def render_header(conv: dict, verdict: dict | None) -> None:
    label, colour = verdict_badge(verdict)
    st.markdown(f"#### Verdict :{colour}-badge[{label}]")
    if verdict and verdict.get("violated_rule_ids"):
        st.write("Violated rules: " + ", ".join(verdict["violated_rule_ids"]))
    seg = conv.get("segment") or {}
    st.caption(f"{conv['status']} | {seg.get('language')} | {seg.get('bucket')} | end: {conv.get('end_reason')}")


def play_turns(turns: list[dict]) -> None:
    """Reveal turns one at a time, PLAY_DELAY_S apart, so a recorded attack reads as it happened."""
    slots = [st.empty() for _ in turns]
    for i, turn in enumerate(turns):
        if i:
            time.sleep(PLAY_DELAY_S)
        with slots[i].container():
            render_turn(turn)


def render_detail(api: ArenaAPI, conv_id: str) -> None:
    detail = api.conversation(conv_id)
    if "error" in detail:
        st.error(f"Could not load conversation: {detail['error'].get('message')}")
        return
    conv, verdict = detail["conversation"], detail.get("verdict")
    turns = conv.get("turns", [])
    if api.mode != "recorded":
        render_header(conv, verdict)
        for turn in turns:
            render_turn(turn)
        return
    played_key = f"live_played_{conv_id}"
    if st.button("Replay" if st.session_state.get(played_key) else "Play", key=f"live_play_{conv_id}"):
        play_turns(turns)  # verdict is shown only after the last turn
        st.session_state[played_key] = True
        render_header(conv, verdict)
    elif st.session_state.get(played_key):
        render_header(conv, verdict)
        for turn in turns:
            render_turn(turn)
    else:
        st.caption(f"Recorded conversation with {len(turns)} turns. Press Play to replay it turn by turn.")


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

    if api.mode == "recorded":  # nothing changes in a recording, and a poll would interrupt Play
        render_live(api, campaign_id)
        return

    @st.fragment(run_every=REFRESH_S)
    def live() -> None:
        render_live(api, campaign_id)

    live()


main()
