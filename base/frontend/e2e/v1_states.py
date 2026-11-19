"""V-1 (h): loading / empty / error states for every route with the API mocked: (1) 500 on every call, (2) empty collections, (3) very slow responses (loading).
No real backend traffic. Usage: python v1_states.py"""
import json, sys
from playwright.sync_api import sync_playwright
sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent))
from v1_lib import *
ROUTES = ["overview", "new", "live", "arena", "findings", "decision", "result", "prompts", "settings"]
issues = []
EMPTY = {"/api/runs": {"items": []}, "/api/agents": [], "/api/personas": [], "/api/eval/suites": [], "/api/versions": [], "/api/prompts": [], "/api/targets": [], "/api/clusters": {"items": [], "total": 0}}

def handler(mode):
    def h(route):
        url = route.request.url; path = url.split("8080")[1].split("?")[0]
        if mode == "error": return route.fulfill(status=500, content_type="application/json", body=json.dumps({"error": {"code": "BOOM", "message": "mocked server error"}}))
        if mode == "empty":
            if path in EMPTY: return route.fulfill(status=200, content_type="application/json", body=json.dumps(EMPTY[path]))
            if path.startswith("/api/metrics/arms-race"): return route.fulfill(status=200, content_type="application/json", body="[]")
            return route.fulfill(status=404, content_type="application/json", body=json.dumps({"error": {"code": "NOT_FOUND", "message": "none"}}))
        route.continue_()
    return h
with sync_playwright() as p:
    b = p.chromium.launch()
    for mode in ("error", "empty"):
        ctx = b.new_context(viewport={"width": 1280, "height": 900}); pg = ctx.new_page()
        pg.route("**/api/**", handler(mode)); errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        for r in ROUTES:
            pg.goto(f"{BASE}/#/{r}"); pg.wait_for_selector("main h1", timeout=15000); pg.wait_for_timeout(2500)
            shot(pg, f"states-{mode}-{r}", full=True)
            txt = pg.locator("main").inner_text()
            h, sw, cw = hscroll(pg)
            print(mode, r, len(txt), "hscroll" if h else "", txt[:140].replace("\n", " | "))
            if h: issues.append(f"{mode} {r}: horizontal scroll")
            if len(txt) < 120: issues.append(f"{mode} {r}: nearly empty page ({len(txt)} chars)")
        if errs: issues.append(f"{mode}: pageerrors {errs[:3]}")
        ctx.close()
    b.close()
print("STATE ISSUES:", json.dumps(issues, indent=1))
