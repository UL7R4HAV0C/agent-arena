"""F-J: Analytics page on real data, plus mocked empty and error states. No console errors, no h-scroll at 1280/1024.
Usage: /home/pv76/.pyenv/versions/3.11.9/bin/python base/frontend/e2e/fj_analytics.py [base_url] [out_dir]"""
import sys, pathlib
from playwright.sync_api import sync_playwright
BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8080"
OUT = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/fj-an"); OUT.mkdir(parents=True, exist_ok=True)
fails = []
def check(c, m):
    if not c: fails.append(m); print("FAIL", m)
with sync_playwright() as p:
    b = p.chromium.launch()
    for w in (1280, 1024):
        for mode in ("real", "empty", "error"):
            ctx = b.new_context(viewport={"width": w, "height": 900}); page = ctx.new_page()
            errs = []
            page.on("console", lambda m: errs.append(m.text) if m.type == "error" or "Content Security Policy" in m.text else None)
            page.on("pageerror", lambda e: errs.append(str(e)))
            if mode == "empty":
                page.route("**/api/analytics/overview*", lambda r: r.fulfill(json={"runs": [], "rules": [], "personas": [], "tactics": [], "totals": {"runs": 0, "completed": 0, "findings": 0, "calls": 0}}))
            if mode == "error":
                page.route("**/api/analytics/overview*", lambda r: r.fulfill(status=500, json={"error": {"code": "X", "message": "boom"}}))
            page.goto(f"{BASE}/#/analytics"); page.wait_for_selector("main h1"); page.wait_for_timeout(6500 if mode == "error" else 1500)
            sw, cw = page.evaluate("[document.documentElement.scrollWidth, document.documentElement.clientWidth]")
            check(sw <= cw, f"{w} {mode}: h-scroll {sw}>{cw}")
            if mode == "real":
                check(page.locator("svg[role=img]").count() >= 1, "charts rendered")
                check(page.locator("text=Tactics").count() >= 1, "tactics card")
                page.locator("details summary").first.click(); page.wait_for_timeout(200)
                check(page.locator("details table tbody tr").count() > 0, "table view")
                page.locator("svg[role=img] rect[tabindex]").first.hover(); page.wait_for_timeout(150)
                check(page.locator("[role=tooltip]").count() == 1, "hover tooltip")
                page.keyboard.press("g"); page.keyboard.press("o"); page.wait_for_timeout(300); page.keyboard.press("g"); page.keyboard.press("c"); page.wait_for_timeout(400)
                check("/analytics" in page.url, "g c opens analytics")
            if mode == "empty": check(page.locator("text=No runs to analyse yet").count() == 1, "empty state")
            if mode == "error": check(page.locator("[role=alert]").count() >= 1, "error state")
            page.screenshot(path=str(OUT / f"{mode}-{w}.png"), full_page=True)
            if mode != "error":
                for e in errs: check(False, f"{w} {mode}: console {e}")
            else:
                for e in errs:
                    if "500" not in e: check(False, f"{w} {mode}: console {e}")
            ctx.close()
    b.close()
print("FAIL" if fails else "OK", fails); sys.exit(1 if fails else 0)
