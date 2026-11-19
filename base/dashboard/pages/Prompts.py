"""Prompts page: every prompt in the MLflow prompt registry with its version and content hash. Read-only."""

import sys
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from api import get_api  # noqa: E402


def render_page(api) -> None:
    st.title("Prompts")
    rows = api.get("/prompts")
    if isinstance(rows, dict) and "error" in rows:
        st.error(f"Could not load the prompt registry: {rows['error'].get('message') or rows['error'].get('code')}")
        st.write("Register prompts from the terminal once the MLflow server is up:")
        st.code("python -m agentbase.arena.cli prompts sync", language="bash")
        return
    if not rows:
        st.write("No prompts registered yet.")
        st.code("python -m agentbase.arena.cli prompts sync", language="bash")
        return
    st.table(
        {
            "Prompt": [r["name"] for r in rows],
            "Kind": [r.get("kind") or "-" for r in rows],
            "Version": [r["version"] for r in rows],
            "sha256": [(r.get("sha256") or "-")[:12] for r in rows],
            "Source": [r.get("source_path") or "-" for r in rows],
        }
    )


render_page(get_api())
