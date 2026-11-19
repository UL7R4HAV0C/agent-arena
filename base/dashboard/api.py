"""Arena REST client for the dashboard. Never raises into a page: failures come back as {"error": {...}}."""

from __future__ import annotations

import os
from typing import Any

import httpx
import streamlit as st

DEFAULT_URL = "http://arena:8000"
TIMEOUT_S = 5.0
MODES = ("live", "recorded")


class ArenaAPI:
    def __init__(
        self,
        base_url: str | None = None,
        mode: str | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = (base_url or os.environ.get("ARENA_URL") or DEFAULT_URL).rstrip("/")
        chosen = (mode or os.environ.get("DASHBOARD_MODE") or "live").lower()
        self.mode = chosen if chosen in MODES else "live"
        self._transport = transport  # tests inject httpx.MockTransport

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
        return self._request("GET", path, params=clean)

    def post(self, path: str, json: dict | None = None) -> Any:
        return self._request("POST", path, json=json)

    def health(self) -> dict:
        return self.get("/healthz")

    def campaigns_status(self, campaign_id: str) -> dict:
        return self.get(f"/campaigns/{campaign_id}")

    def conversations(self, **filters: Any) -> dict:
        return self.get("/conversations", **filters)

    def conversation(self, id: str) -> dict:  # noqa: A002 - name fixed by the plan's interface
        return self.get(f"/conversations/{id}")


@st.cache_resource
def get_api() -> ArenaAPI:
    return ArenaAPI()
