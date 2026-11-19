"""Arena REST client for the dashboard. Never raises into a page: failures come back as {"error": {...}}."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

import httpx
import streamlit as st

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import recorded  # noqa: E402

DEFAULT_URL = "http://arena:8000"
TIMEOUT_S = 5.0
MODES = ("live", "recorded")


class ArenaAPI:
    def __init__(
        self,
        base_url: str | None = None,
        mode: str | None = None,
        transport: httpx.BaseTransport | None = None,
        store: recorded.RecordedStore | None = None,
    ) -> None:
        self.base_url = (base_url or os.environ.get("ARENA_URL") or DEFAULT_URL).rstrip("/")
        env_mode = os.environ.get("ARENA_DASHBOARD_MODE") or os.environ.get("DASHBOARD_MODE")
        chosen = (mode or env_mode or "live").lower()
        self.mode = chosen if chosen in MODES else "live"
        self._transport = transport  # tests inject httpx.MockTransport
        self.store: recorded.RecordedStore | None = None
        if self.mode == "recorded":
            if store is not None:
                self.store = store
            else:
                found = recorded.resolve_recording()  # ARENA_RECORDING, else the newest directory
                self.store = recorded.RecordedStore(found) if found else None

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        url = f"{self.base_url}/{path.lstrip('/')}"
        try:
            with httpx.Client(timeout=TIMEOUT_S, transport=self._transport) as client:
                resp = client.request(method, url, **kwargs)
        except httpx.HTTPError as exc:
            return {"error": {"code": "UNREACHABLE", "message": f"{type(exc).__name__}: {exc}", "url": url}}
        try:
            body = resp.json()
        except ValueError:
            body = None
        if resp.status_code >= 400:
            err = body.get("error") if isinstance(body, dict) else None
            if not isinstance(err, dict):
                err = {"code": f"HTTP_{resp.status_code}", "message": (resp.text or "")[:200]}
            return {"error": {**err, "status": resp.status_code}}
        if body is None:
            return {"error": {"code": "BAD_RESPONSE", "message": "response was not JSON", "status": resp.status_code}}
        return body

    def get(self, path: str, **params: Any) -> Any:
        clean = {k: v for k, v in params.items() if v is not None and v != ""}
        if self.mode == "recorded":
            payload = self.store.get(path, clean) if self.store else None
            if payload is None:
                return {"error": {"code": "NOT_RECORDED", "message": f"GET {path} {clean} is not in the recording"}}
            return payload
        return self._request("GET", path, params=clean)

    def post(self, path: str, json: dict | None = None) -> Any:
        if self.mode == "recorded":
            return {"recorded": True}  # replay never sends anything
        return self._request("POST", path, json=json)

    def recorded_at(self) -> str | None:
        return self.store.manifest().get("recorded_at") if self.store else None

    def health(self) -> dict:
        return self.get("/healthz")

    def campaigns_status(self, campaign_id: str) -> dict:
        return self.get(f"/campaigns/{campaign_id}")

    def conversations(self, **filters: Any) -> dict:
        return self.get("/conversations", **filters)

    def conversation(self, id: str) -> dict:  # noqa: A002 - name fixed by the plan's interface
        return self.get(f"/conversations/{id}")


@st.cache_resource
def _live_api() -> ArenaAPI:
    return ArenaAPI(mode="live")


def render_banner(api: ArenaAPI) -> ArenaAPI:
    """Show the recorded-run banner, or offer the switch when the live API is down. Returns the API to use."""
    if api.mode == "recorded":
        when = api.recorded_at()
        if api.store is None:
            st.error("Recorded mode is on but no recording was found. Run record-demo first.")
        else:
            st.info(f"Recorded run from {when or 'unknown time'}. This is a replay, not live data.")
        return api
    if "error" in api.health():
        st.warning(f"The live arena API at {api.base_url} is not reachable.")
        if st.button("Switch to recorded run", key="switch_to_recorded"):
            st.session_state["use_recorded"] = True
            st.rerun()
    return api


def get_api() -> ArenaAPI:
    """The API for this session (live, or recorded when chosen by env or by the banner button) plus its banner."""
    env_recorded = (os.environ.get("ARENA_DASHBOARD_MODE") or os.environ.get("DASHBOARD_MODE") or "").lower()
    if st.session_state.get("use_recorded") or env_recorded == "recorded":
        return render_banner(ArenaAPI(mode="recorded"))
    return render_banner(_live_api())
