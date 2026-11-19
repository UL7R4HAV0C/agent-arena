"""P-B: Arena + Findings against REAL past campaigns via the dev-only ?campaign=<id>[,<id>...] override.
Usage: python e2e/pb_real.py [base_url] [out_dir]   (default http://127.0.0.1:5173)"""
import sys, pathlib
from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5173"
OUT = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/pb"); OUT.mkdir(parents=True, exist_ok=True)
C = ["fc689079-f303-4c4c-97d8-9788dbe6888e", "c868d204-944e-413b-b59e-57b75d399a13", "4892b4c2-ab6a-4457-a777-e68b4d664e83"]
fails = []
with sync_playwright() as p:
    b = p.chromium.launch()
    for w in (1280, 1024):
        page = b.new_context(viewport={"width": w, "height": 900}).new_page()
        errs = []
        page.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: errs.append(str(e)))
        page.goto(f"{BASE}/#/arena?campaign={','.join(C)}"); page.wait_for_selector("article[role=button]"); page.wait_for_timeout(2500)
        page.screenshot(path=str(OUT / f"arena-{w}.png"))
        if w == 1280:
            page.click("article[role=button] >> nth=0"); page.wait_for_timeout(1200)
            page.screenshot(path=str(OUT / "arena-drawer.png"))
            page.evaluate("document.querySelector('aside[role=dialog] .overflow-y-auto').scrollTo(0, 99999)"); page.wait_for_timeout(300); page.screenshot(path=str(OUT / "arena-drawer-b.png"))
            page.keyboard.press("Escape")
        page.goto(f"{BASE}/#/findings?campaign={','.join(C)}"); page.wait_for_selector("table"); page.wait_for_timeout(3500)
        page.screenshot(path=str(OUT / f"findings-{w}.png"))
        page.evaluate("window.scrollTo(0, 700)"); page.wait_for_timeout(300); page.screenshot(path=str(OUT / f"findings-{w}-b.png"))
        page.evaluate("window.scrollTo(0, 2300)"); page.wait_for_timeout(300); page.screenshot(path=str(OUT / f"findings-{w}-c.png"))
        sw, cw = page.evaluate("[document.documentElement.scrollWidth, document.documentElement.clientWidth]")
        if sw > cw: fails.append(f"{w}: hscroll {sw}>{cw}")
        if w == 1280:
            with page.expect_download() as d: page.click("text=Owner report")
            d.value.save_as(str(OUT / "owner-report.md"))
        fails += [f"{w}: {e}" for e in errs]
    b.close()
print("FAILS:", fails or "none")
