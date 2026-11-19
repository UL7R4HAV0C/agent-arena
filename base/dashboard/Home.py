"""Agent Arena dashboard (Streamlit, read-only against the arena REST API). Foundation: status page only."""

import os

import httpx
import streamlit as st

ARENA_URL = os.environ.get("ARENA_URL", "http://arena:8000")

st.set_page_config(page_title="Agent Arena", layout="wide")
st.title("Agent Arena")

try:
    health = httpx.get(f"{ARENA_URL}/healthz", timeout=3).json()
    st.success(f"Arena is up. LLM mode: {health['llm_mode']}. Kill switch: {health['killed']}")
except Exception as exc:  # noqa: BLE001 - show any connectivity problem to the operator
    st.error(f"Cannot reach the arena API at {ARENA_URL}: {exc}")

st.caption("Live conversations, failures, TE-01 report, gate verdict and arms-race chart are added by later tasks.")
