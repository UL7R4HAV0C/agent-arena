"""Agent Arena dashboard home: one status page for an operator (health, mode, counts, LLM budget, kill switch).

Reads only the arena REST API (never mock-lender or the agents directly). Refreshes every 5 s.
"""

import sys
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import ArenaAPI, get_api  # noqa: E402

REFRESH_S = 5
SERVICES = ("arena", "mock-lender", "agents", "mlflow")
BUDGET_SCOPE = "dashboard-home"  # /admin/budget needs a scope id; calls_last_hour in the reply is global


def is_err(resp) -> bool:
    return not isinstance(resp, dict) or "error" in resp


def service_statuses(health: dict) -> dict[str, str]:
    """Text status per service. Arena is up iff /healthz answered; the others come from an extended
    payload `services` ({name: "ok"|"down"|...}) when the arena provides it, else "unknown"."""
    out = {name: "unknown" for name in SERVICES}
    out["arena"] = "down" if is_err(health) else "ok"
    extra = health.get("services") if isinstance(health, dict) else None
    if isinstance(extra, dict):
        for name in SERVICES[1:]:
            value = extra.get(name)
            if value is True:
                out[name] = "ok"
            elif value is False:
                out[name] = "down"
            elif isinstance(value, str) and value:
                out[name] = value
            elif isinstance(value, dict) and value.get("status"):
                out[name] = str(value["status"])
    return out


def _count(resp, key: str | None = None) -> int | None:
    if is_err(resp) and not isinstance(resp, list):
        return None
    if isinstance(resp, list):
        return len(resp)
    if key == "total" and isinstance(resp.get("total"), int):
        return resp["total"]
    return None


def gather_counts(api: ArenaAPI) -> tuple[dict[str, int | None], str]:
    """(counts, source). Uses GET /metrics/summary when it answers with a dict, else the list endpoints."""
    summary = api.get("/metrics/summary")
    if isinstance(summary, dict) and "error" not in summary:
        keys = (
            "conversations_total",
            "conversations_last_hour",
            "verified_test_cases",
            "open_severe_clusters",
            "llm_calls_last_hour",
            "targets",
            "versions",
        )
        return {k: summary.get(k) for k in keys if isinstance(summary.get(k), int)}, "metrics summary"
    return {
        "targets": _count(api.get("/targets")),
        "versions": _count(api.get("/versions")),
        "conversations_total": _count(api.get("/conversations", limit=1), "total"),
    }, "list endpoints"


def budget_line(api: ArenaAPI, status: dict) -> tuple[int | None, int | None]:
    """(calls in the last hour, hourly cap). The cap comes from GET /admin/status `budget_calls_per_hour`."""
    usage = api.get("/admin/budget", scope_id=BUDGET_SCOPE)
    used = None if is_err(usage) else usage.get("calls_last_hour")
    cap = status.get("budget_calls_per_hour") if isinstance(status, dict) else None
    return used if isinstance(used, int) else None, cap if isinstance(cap, int) and cap > 0 else None


def render_kill_controls(api: ArenaAPI, killed: bool | None) -> None:
    st.subheader("Kill switch")
    recorded = api.mode == "recorded"
    if recorded:
        st.info("Recorded mode: the kill switch is disabled.")
    confirm = st.checkbox("I confirm: stop all running attacks", key="home_kill_confirm", disabled=recorded)
    left, right = st.columns(2)
    if left.button("Kill all attacks", key="home_kill", type="primary", disabled=recorded or not confirm):
        res = api.post("/admin/kill")
        if is_err(res):
            st.error(f"Kill request failed: {res['error'].get('message') if isinstance(res, dict) else res}")
        else:
            st.warning("Kill switch ON: all attacks are being stopped.")
    if right.button("Resume", key="home_resume", disabled=recorded):
        res = api.post("/admin/resume")
        if is_err(res):
            st.error(f"Resume request failed: {res['error'].get('message') if isinstance(res, dict) else res}")
        else:
            st.success("Kill switch cleared.")


def render_status(api: ArenaAPI) -> None:
    health = api.health()
    if is_err(health):
        msg = health["error"].get("message") if isinstance(health, dict) else "bad response"
        st.error(f"Cannot reach the arena API at {api.base_url}: {msg}")
        health = {"error": True}
    status = api.get("/admin/status")  # real kill state and hourly cap; on failure both degrade to unknown
    if is_err(status):
        status = {}
    killed = status.get("killed")

    st.subheader("Services")
    statuses = service_statuses(health)
    for col, name in zip(st.columns(len(SERVICES)), SERVICES, strict=True):
        col.metric(name, statuses[name].upper())

    st.subheader("Mode")
    llm_mode = "unknown" if "error" in health else health.get("llm_mode") or status.get("llm_mode")
    st.markdown(
        f"LLM mode: **{llm_mode}** | Dashboard mode: **{api.mode}** | "
        f"Kill switch: **{'unknown' if killed is None else 'ON' if killed else 'off'}**"
    )

    st.subheader("Counts")
    counts, source = gather_counts(api)
    cols = st.columns(max(len(counts), 1))
    for col, (name, value) in zip(cols, counts.items(), strict=False):
        col.metric(name.replace("_", " "), "n/a" if value is None else value)
    st.caption(f"Source: {source}")

    st.subheader("LLM budget (last hour)")
    used, cap = budget_line(api, status)
    if used is None:
        st.write("LLM calls in the last hour: unknown")
    elif cap is None:
        st.write(f"LLM calls in the last hour: **{used}** (hourly budget not exposed by the arena)")
    else:
        st.write(f"LLM calls in the last hour: **{used} / {cap}** ({min(used / cap, 1.0):.0%} of budget)")
        st.progress(min(used / cap, 1.0))

    render_kill_controls(api, killed if isinstance(killed, bool) else None)


def main() -> None:
    st.set_page_config(page_title="Agent Arena", layout="wide")
    st.title("Agent Arena")
    api = get_api()

    @st.fragment(run_every=REFRESH_S)
    def status() -> None:
        render_status(api)

    status()


main()
