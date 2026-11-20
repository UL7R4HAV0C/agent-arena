"""While a run is live, round-table pages must not request /rounds/* early (404) nor log console errors."""
import sys
from playwright.sync_api import sync_playwright
BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8080"
bad = []
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_context(viewport={"width": 1280, "height": 900}).new_page()
    errs = []
    pg.on("console", lambda m: errs.append(f"console.{m.type}: {m.text}") if m.type == "error" else None)
    pg.on("pageerror", lambda e: errs.append(f"pageerror: {e}"))
    pg.on("response", lambda r: errs.append(f"HTTP {r.status} {r.url}") if "/api/" in r.url and r.status >= 400 else None)
    for r in ["report", "result", "findings", "live", "overview", "arena"]:
        errs.clear(); pg.goto(f"{BASE}/#/{r}"); pg.wait_for_selector("main h1", timeout=10000); pg.wait_for_timeout(8000)
        print(r, errs or "ok"); bad += errs
    b.close()
sys.exit(1 if bad else 0)
