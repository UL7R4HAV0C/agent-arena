"""V-1 shared helpers: browser watchers (console errors, failed /api requests, horizontal scroll), screenshots, API ground truth.
Python: /home/pv76/.pyenv/versions/3.11.9/bin/python  (playwright installed there)."""
import json, pathlib, time, urllib.request, urllib.error

BASE = "http://127.0.0.1:8080"
API = "http://127.0.0.1:8000"
OUT = pathlib.Path("/tmp/arena/v1")
OUT.mkdir(parents=True, exist_ok=True)
# No allow-list: GET /calibration is no longer called while the judge is not calibrated, so every console error and every 4xx/5xx counts.
ALLOWED_404 = ()


def api(path, method="GET", body=None, timeout=20):
    req = urllib.request.Request(API + path, method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            t = r.read().decode()
            return r.status, (json.loads(t) if t else None)
    except urllib.error.HTTPError as e:
        t = e.read().decode()
        try: return e.code, json.loads(t)
        except Exception: return e.code, t


class Watch:
    """Collects console errors, pageerrors, failed /api responses and request failures for a page."""
    def __init__(self, page, label=""):
        self.items = []
        self.label = label
        page.on("console", lambda m: self.items.append(f"console.{m.type}: {m.text}") if m.type == "error" or "Content Security Policy" in m.text else None)
        page.on("pageerror", lambda e: self.items.append(f"pageerror: {e}"))
        def resp(r):
            if "/api/" in r.url and r.status >= 400 and not any(a in r.url for a in ALLOWED_404):
                self.items.append(f"HTTP {r.status} {r.request.method} {r.url}")
        page.on("response", resp)
        page.on("requestfailed", lambda r: self.items.append(f"requestfailed {r.url} {r.failure}") if "/api/" in r.url and "stream" not in r.url else None)

    def drain(self):
        x = list(self.items); self.items.clear(); return x


def hscroll(page):
    sw, cw = page.evaluate("[document.documentElement.scrollWidth, document.documentElement.clientWidth]")
    return sw > cw + 1, sw, cw


def shot(page, name, full=False):
    p = OUT / f"{name}.png"
    page.screenshot(path=str(p), full_page=full)
    return p


def goto(page, route, wait="main h1", settle=900):
    page.goto(f"{BASE}/#/{route}")
    page.wait_for_selector(wait, timeout=15000)
    page.wait_for_timeout(settle)


def active_run():
    s, d = api("/runs")
    return d["items"][0] if d and d.get("items") else None
