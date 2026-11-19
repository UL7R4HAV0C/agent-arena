"""Altair charts for the Eval Report page. Colour is only a second cue: verdicts and flags are also text."""

from __future__ import annotations

import altair as alt
import pandas as pd

VERDICT_COLOUR = {
    "improved": "#2e7d32",
    "equivalent": "#546e7a",
    "regressed": "#c62828",
    "inconclusive": "#ef6c00",
}


def ci_chart(rows: list[dict], margin: float, min_effect: float) -> alt.Chart:
    """One row per version or metric: point (delta), interval, zero line and the shaded equivalence band.

    Row keys: label, delta, ci_low, ci_high, verdict. The band spans -margin..+margin; dashed ticks mark +-min_effect.
    """
    data = pd.DataFrame(
        [
            {
                "label": str(r["label"]),
                "delta": float(r["delta"]),
                "ci_low": float(r["ci_low"]),
                "ci_high": float(r["ci_high"]),
                "verdict": str(r.get("verdict", "inconclusive")),
            }
            for r in rows
        ],
        columns=["label", "delta", "ci_low", "ci_high", "verdict"],
    )
    title = "Candidate minus baseline (pass-rate difference)"
    x = alt.X("delta:Q", title=title)
    band = (
        alt.Chart(pd.DataFrame({"lo": [-margin], "hi": [margin], "name": [f"equivalence band +-{margin:g}"]}))
        .mark_rect(opacity=0.18, color="#78909c")
        .encode(x=alt.X("lo:Q", title=title), x2="hi:Q", tooltip=["name:N"])
    )
    zero = alt.Chart(pd.DataFrame({"z": [0.0]})).mark_rule(color="black").encode(x="z:Q")
    effect = (
        alt.Chart(pd.DataFrame({"e": [-min_effect, min_effect]}))
        .mark_rule(strokeDash=[4, 4], color="#90a4ae")
        .encode(x="e:Q")
    )
    colour = alt.Color(
        "verdict:N",
        scale=alt.Scale(domain=list(VERDICT_COLOUR), range=list(VERDICT_COLOUR.values())),
        legend=alt.Legend(title="Verdict"),
    )
    interval = (
        alt.Chart(data)
        .mark_rule(strokeWidth=3)
        .encode(y=alt.Y("label:N", title=None), x="ci_low:Q", x2="ci_high:Q", color=colour)
    )
    point = (
        alt.Chart(data)
        .mark_point(filled=True, size=90)
        .encode(y="label:N", x=x, color=colour, tooltip=["label", "delta", "ci_low", "ci_high", "verdict"])
    )
    return alt.layer(band, zero, effect, interval, point).properties(height=max(80, 50 * max(1, len(rows))))


def segment_heatmap(segments: list[dict]) -> alt.Chart:
    """Rows are dimension/value, one cell coloured by delta; text is "delta (n)" plus "FLAGGED" where flagged."""
    data = pd.DataFrame(
        [
            {
                "segment": f"{s['dimension']}: {s['value']}",
                "column": "delta",
                "delta": float(s["delta"]),
                "cell": f"{s['delta']:+.3f} ({s['n_pairs']})" + (" FLAGGED" if s.get("flagged_regression") else ""),
                "flagged": bool(s.get("flagged_regression")),
            }
            for s in segments
        ],
        columns=["segment", "column", "delta", "cell", "flagged"],
    )
    base = alt.Chart(data).encode(y=alt.Y("segment:N", title=None), x=alt.X("column:N", title=None))
    rect = base.mark_rect().encode(
        color=alt.Color("delta:Q", scale=alt.Scale(domain=[-0.3, 0, 0.3], range=["#ef9a9a", "#f5f5f5", "#a5d6a7"])),
        stroke=alt.condition("datum.flagged", alt.value("#b71c1c"), alt.value("#ffffff")),
        strokeWidth=alt.condition("datum.flagged", alt.value(3), alt.value(1)),
        tooltip=["segment", "cell"],
    )
    text = base.mark_text(color="black").encode(text="cell:N")
    return (rect + text).properties(height=max(60, 28 * max(1, len(segments))))
