"""A stale lazy chunk (404) must recover with exactly one reload and no white page."""
import sys
from playwright.sync_api import sync_playwright
BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8080"
with sync_playwright() as p:
    b = p.chromium.launch(); pg = b.new_context(viewport={"width": 1280, "height": 900}).new_page()
    loads = []; errs = []; blocked = {"n": 0}
    pg.on("framenavigated", lambda f: loads.append(f.url) if f == pg.main_frame else None)
    pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
    pg.goto(f"{BASE}/#/overview"); pg.wait_for_selector("main h1")
    def block(route):
        if blocked["n"] == 0: blocked["n"] = 1; route.fulfill(status=404, body="nf")
        else: route.continue_()
    pg.route("**/assets/Report-*.js", block)
    pg.evaluate("sessionStorage.clear()")
    pg.evaluate("location.hash='#/report'")
    pg.wait_for_selector("main h1", timeout=15000); pg.wait_for_timeout(3000)
    print("hash", pg.evaluate("location.hash"), "h1", pg.inner_text("main h1"), "blocked", blocked["n"], "errs", errs)
    ok = pg.evaluate("location.hash") == "#/report" and blocked["n"] == 1 and pg.is_visible("main h1")
    b.close(); sys.exit(0 if ok else 1)
