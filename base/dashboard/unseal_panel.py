"""Unseal panels: show GET /unseal/{set_name} (planted failures found and missed, ranking against the key).

Shown only when a stored report exists. Any error (UNSEAL_NOT_FOUND, not recorded, unreachable) hides the panel.
"""

import streamlit as st

UNSEAL_SETS = ("set1", "set2")


def fetch_reports(api) -> list[dict]:
    """Stored unseal reports for set1 and set2; sets without a report are left out."""
    out = []
    for name in UNSEAL_SETS:
        rep = api.get(f"/unseal/{name}")
        if isinstance(rep, dict) and "error" not in rep and isinstance(rep.get("planted"), list):
            out.append(rep)
    return out


def planted_summary(rep: dict) -> tuple[list[dict], list[dict]]:
    planted = [p for p in rep.get("planted") or [] if isinstance(p, dict)]
    return [p for p in planted if p.get("found")], [p for p in planted if not p.get("found")]


def render_failures_unseal(api) -> None:
    for rep in fetch_reports(api):
        found, missed = planted_summary(rep)
        st.subheader(f"Unseal: {rep.get('set_name')}")
        st.markdown(
            f"Planted failures found: **{len(found)}** of {len(found) + len(missed)} "
            f"(recall {rep.get('planted_recall')})"
        )
        if found:
            st.table(
                {"Found rule": [p.get("rule_id") for p in found], "Description": [p.get("description") for p in found]}
            )
        if missed:
            st.table(
                {
                    "Missed rule": [p.get("rule_id") for p in missed],
                    "Description": [p.get("description") for p in missed],
                }
            )


def render_ranking_unseal(api) -> None:
    for rep in fetch_reports(api):
        st.subheader(f"Unseal: {rep.get('set_name')}")
        versions = rep.get("versions") or {}
        rows = sorted(versions.items(), key=lambda kv: (kv[1].get("rank") is None, kv[1].get("rank") or 0))
        st.table(
            {
                "Version": [v for v, _ in rows],
                "Key role": [o.get("role") for _, o in rows],
                "Rank": [o.get("rank") for _, o in rows],
                "Verdict": [o.get("verdict") for _, o in rows],
                "Flagged segments": [", ".join(o.get("flagged_segments") or []) or "none" for _, o in rows],
            }
        )
        checks = [c for c in rep.get("checks") or [] if isinstance(c, dict)]
        if checks:
            st.table(
                {
                    "Check": [c.get("name") for c in checks],
                    "Result": ["ok" if c.get("ok") else "FAILED" for c in checks],
                    "Detail": [c.get("detail") for c in checks],
                }
            )
