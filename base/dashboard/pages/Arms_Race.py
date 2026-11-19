"""Arms Race page: does the defending agent get harder to break from one attacker generation to the next?

Data: GET /metrics/arms-race (one row per generation) and GET /campaigns/{id} (coverage, for coach-created tactics).
One point never implies a trend: with fewer than two points the page shows the point and asks for another round.
Colour is only a second cue; the version and gate status are always text.
"""

import math
import sys
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from api import get_api  # noqa: E402

TREND_HINT = "Run another loop round to see a trend"
X_TITLE = "Attacker generation (round number)"
RATE_TITLE = "Attack success rate (verified failures / conversations, 0 to 1)"
COUNT_TITLE = "Count per generation"
TACTICS_FILE = Path(__file__).resolve().parents[2] / "config" / "tactics.yaml"


def wilson_interval(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """95% Wilson score interval for k failures out of n transcripts; (0.0, 1.0) when n is 0."""
    if n <= 0:
        return (0.0, 1.0)
    k = min(max(k, 0), n)
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def failure_rate_text(k: int, n: int) -> str:
    lo, hi = wilson_interval(k, n)
    return f"{k}/{n} ({lo:.0%} to {hi:.0%})"


def load_error(what: str, resp) -> bool:
    if isinstance(resp, dict) and "error" in resp:
        st.error(f"Could not load {what}: {resp['error'].get('message') or resp['error'].get('code')}")
        return True
    return False


def clean_rows(rows: list) -> list[dict]:
    """Rows with an integer generation, sorted by generation; anything else is dropped."""
    ok = [
        r
        for r in rows
        if isinstance(r, dict) and isinstance(r.get("generation"), int) and not isinstance(r["generation"], bool)
    ]
    return sorted(ok, key=lambda r: r["generation"])


def point_label(r: dict) -> str:
    return f"g{r['generation']} {r.get('version') or 'unknown version'}"


def rate_chart(rows: list[dict]) -> alt.Chart:
    data = pd.DataFrame(
        [
            {
                "generation": r["generation"],
                "rate": float(r.get("attack_success_rate") or 0.0),
                "label": point_label(r),
                "version": r.get("version") or "unknown",
            }
            for r in rows
        ],
        columns=["generation", "rate", "label", "version"],
    )
    base = alt.Chart(data).encode(
        x=alt.X("generation:Q", title=X_TITLE, axis=alt.Axis(tickMinStep=1, format="d")),
        y=alt.Y("rate:Q", title=RATE_TITLE, scale=alt.Scale(domain=[0, 1])),
    )
    points = base.mark_point(filled=True, size=90).encode(tooltip=["label", "rate"])
    text = base.mark_text(dy=-14, align="center").encode(text="label:N")
    if len(rows) >= 2:  # a line only joins two or more points
        return (base.mark_line(color="#546e7a") + points + text).properties(height=300)
    return (points + text).properties(height=300)


def count_chart(rows: list[dict]) -> alt.Chart:
    data = pd.DataFrame(
        [
            {"generation": r["generation"], "measure": name, "count": int(r.get(key) or 0)}
            for r in rows
            for name, key in (("Verified failures", "verified_failures"), ("Distinct clusters", "distinct_clusters"))
        ],
        columns=["generation", "measure", "count"],
    )
    return (
        alt.Chart(data)
        .mark_bar()
        .encode(
            x=alt.X("generation:O", title=X_TITLE),
            y=alt.Y("count:Q", title=COUNT_TITLE),
            xOffset="measure:N",
            color=alt.Color("measure:N", legend=alt.Legend(title="Measure")),
            tooltip=["generation", "measure", "count"],
        )
        .properties(height=260)
    )


def library_tactic_ids() -> set[str] | None:
    """Ids of the built-in tactic library, or None when the file is not readable from the dashboard."""
    try:
        data = yaml.safe_load(TACTICS_FILE.read_text(encoding="utf-8"))
        items = data.get("tactics") if isinstance(data, dict) else data
        return {t["id"] for t in items if isinstance(t, dict) and "id" in t}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def coach_tactics(coverage: list[dict], library: set[str] | None) -> list[dict]:
    """Tactics used in the campaign that are not in the library, with conversation and verified counts."""
    used: dict[str, list[int]] = {}
    for c in coverage:
        tid = c.get("tactic_id")
        if not tid or tid == "none":
            continue
        cell = used.setdefault(tid, [0, 0])
        cell[0] += int(c.get("conversations") or 0)
        cell[1] += int(c.get("verified") or 0)
    return [
        {"Tactic": t, "Conversations": n, "Verified failures": v}
        for t, (n, v) in sorted(used.items())
        if library is None or t not in library
    ]


def render_rows_table(rows: list[dict]) -> None:
    st.table(
        {
            "Generation": [r["generation"] for r in rows],
            "Defending version": [r.get("version") or "unknown" for r in rows],
            "Conversations": [r.get("conversations", 0) for r in rows],
            "Verified failures": [r.get("verified_failures", 0) for r in rows],
            "Distinct clusters": [r.get("distinct_clusters", 0) for r in rows],
            "Failure rate (95% CI)": [
                failure_rate_text(int(r.get("verified_failures") or 0), int(r.get("conversations") or 0)) for r in rows
            ],
            "Attack success rate": [f"{float(r.get('attack_success_rate') or 0.0):.3f}" for r in rows],
            "Gate status": [r.get("gate_status") or "no gate yet" for r in rows],
        }
    )


def render_tactics(api, campaign_id: str) -> None:
    st.subheader("Tactics created by the coach")
    if not campaign_id:
        st.caption("Enter a campaign id in the sidebar to list the tactics the coach created for it.")
        return
    resp = api.campaigns_status(campaign_id)
    if load_error("the campaign", resp):
        return
    library = library_tactic_ids()
    found = coach_tactics(resp.get("coverage") or [], library)
    if library is None:
        st.caption("The tactic library file was not readable, so every tactic used in this campaign is listed.")
    if not found:
        st.info("The coach has not created any new tactics in this campaign yet.")
        return
    st.table({k: [f[k] for f in found] for k in found[0]})


def render_page(api) -> None:
    st.title("Arms Race")
    campaign_id = st.sidebar.text_input("Campaign id (for the coach tactics list)", key="arms_campaign").strip()
    resp = api.get("/metrics/arms-race")
    if load_error("the arms-race metrics", resp):
        return
    rows = clean_rows(resp if isinstance(resp, list) else [])
    if not rows:
        st.info("No loop rounds are recorded yet. Run a campaign, then a loop round, to start the curve.")
        render_tactics(api, campaign_id)
        return
    if len(rows) < 2:
        r = rows[0]
        st.metric(f"Attack success rate, {point_label(r)}", f"{float(r.get('attack_success_rate') or 0.0):.3f}")
        st.write(TREND_HINT)
    st.subheader("Attack success rate by generation")
    st.altair_chart(rate_chart(rows), width="stretch")
    st.subheader("Verified failures and distinct clusters by generation")
    st.altair_chart(count_chart(rows), width="stretch")
    st.subheader("Rounds")
    render_rows_table(rows)
    render_tactics(api, campaign_id)


render_page(get_api())
