"""Team colours check: red team chips are crimson (not severity red), no console errors / horizontal scroll, screenshots.
Usage: /home/pv76/.pyenv/versions/3.11.9/bin/python base/frontend/e2e/fv_teams.py [base_url] [out_dir]"""
import sys, pathlib
from playwright.sync_api import sync_playwright
BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8080"
OUT = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/fv-teams"); OUT.mkdir(parents=True, exist_ok=True)
fails = []
with sync_playwright() as p:
    b = p.chromium.launch()
    for w in (1280, 1440):
        pg = b.new_context(viewport={"width": w, "height": 900}).new_page()
        errs = []
        pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
        pg.on("pageerror", lambda e: errs.append(str(e)))
        for r in ["overview", "arena", "coach", "roles", "decision", "result", "findings"]:
            pg.goto(f"{BASE}/#/{r}"); pg.wait_for_selector("main h1"); pg.wait_for_timeout(1400)
            sw, cw = pg.evaluate("[document.documentElement.scrollWidth, document.documentElement.clientWidth]")
            if sw > cw: fails.append(f"{w} {r} hscroll")
            pg.screenshot(path=str(OUT / f"{r}-{w}.png"))
        pg.goto(f"{BASE}/#/coach"); pg.wait_for_timeout(800)
        col = pg.evaluate("getComputedStyle(document.querySelector('main h1').parentElement.querySelector('span[class*=team-red]')||document.body).color")
        if "179, 18, 60" not in col: fails.append(f"{w} coach chip colour {col}")
        pg.goto(f"{BASE}/#/roles"); pg.wait_for_timeout(1200)
        if pg.locator("article span.text-team-red", has_text="Red team").count() == 0 and pg.locator("article:has-text('Red team')").count() == 0: fails.append("roles red chip missing")
        if errs: fails.append(f"{w} console errors {errs[:3]}")
    b.close()
print("FAILS", fails); sys.exit(1 if fails else 0)
