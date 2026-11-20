"""Smoke test: visit every route, assert no console errors / failed requests and no horizontal scroll, save screenshots.

Usage (WSL):  /home/pv76/.pyenv/versions/3.11.9/bin/python base/frontend/e2e/smoke.py [base_url] [out_dir]   (pyenv shim python3 has no playwright inside base/)
Default base_url http://127.0.0.1:8080 (docker) ; use http://127.0.0.1:5173 for `npm run dev`.
"""
import sys, pathlib
from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8080"
OUT = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/fe-smoke")
OUT.mkdir(parents=True, exist_ok=True)
ROUTES = ["overview", "new", "live", "arena", "findings", "decision", "result", "report", "label", "prompts", "playground", "compare", "versions", "analytics", "agents", "coach", "judge", "roles", "settings"]
WIDTHS = [1280, 1024, 1440, 1920]  # horizontal scroll is asserted at every width

failures = []
with sync_playwright() as p:
    browser = p.chromium.launch()
    for w in WIDTHS:
        ctx = browser.new_context(viewport={"width": w, "height": 900})
        page = ctx.new_page()
        errors = []
        page.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}") if m.type == "error" or "Content Security Policy" in m.text else None)  # zero console errors allowed, CSP violations included
        page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
        page.on("response", lambda r: errors.append(f"HTTP {r.status} {r.url}") if "/api/" in r.url and r.status >= 400 else None)
        for r in ROUTES:
            errors.clear()
            page.goto(f"{BASE}/#/{r}")
            page.wait_for_selector("main h1", timeout=10000)
            page.wait_for_timeout(1400)  # let queries + entrance animation settle
            sw, cw = page.evaluate("[document.documentElement.scrollWidth, document.documentElement.clientWidth]")
            if sw > cw:
                failures.append(f"{w}px /{r}: horizontal scroll ({sw} > {cw})")
            for e in errors:
                failures.append(f"{w}px /{r}: {e}")
            page.screenshot(path=str(OUT / f"{r}-{w}.png"), full_page=False)
        if w == 1280:
            # node side panel on the idle chart
            page.goto(f"{BASE}/#/overview")
            page.wait_for_selector(".wf-node")
            page.click(".wf-node[aria-label^='Judge']")
            page.wait_for_timeout(600)
            page.screenshot(path=str(OUT / "overview-node-panel.png"))
        ctx.close()
    browser.close()

if failures:
    print("FAIL")
    for f in failures:
        print(" -", f)
    sys.exit(1)
print("OK: all routes clean at", WIDTHS, "screenshots in", OUT)
