"""Agent Arena dashboard (Streamlit, read-only against the arena REST API)."""

import sys
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import ArenaAPI, get_api  # noqa: E402


def render_sidebar(api: ArenaAPI) -> dict:
    health = api.health()
    with st.sidebar:
        st.subheader("Status")
        if "error" in health:
            st.caption("LLM mode: unknown")
            st.caption("Kill switch: unknown")
        else:
            st.caption(f"LLM mode: {health.get('llm_mode')}")
            st.caption(f"Kill switch: {'ON' if health.get('killed') else 'off'}")
        st.caption(f"Dashboard mode: {api.mode}")
    return health


def render_status(api: ArenaAPI) -> None:
    health = render_sidebar(api)
    if "error" in health:
        st.error(f"Cannot reach the arena API at {api.base_url}: {health['error'].get('message')}")
    else:
        st.success(f"Arena is up. LLM mode: {health['llm_mode']}. Kill switch: {health['killed']}")
    st.caption("Failures, TE-01 report, gate verdict and arms-race chart are added by later tasks.")


def main() -> None:
    st.set_page_config(page_title="Agent Arena", layout="wide")
    st.title("Agent Arena")
    render_status(get_api())


main()
