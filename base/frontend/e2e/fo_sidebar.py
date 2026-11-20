"""F-O: sidebar collapse, groups, Ctrl+B, drawer, persistence. Usage: python fo_sidebar.py [base_url] [out_dir]"""
import sys, pathlib
from playwright.sync_api import sync_playwright
BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8080"
OUT = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/fo-sidebar"); OUT.mkdir(parents=True, exist_ok=True)
fails = []
def check(c, m):
    print("ok  " if c else "FAIL", m)
    if not c: fails.append(m)
W = lambda pg: pg.evaluate("document.querySelector('aside').getBoundingClientRect().width")
with sync_playwright() as p:
    b = p.chromium.launch()
    for w in (1920, 1440, 1280, 1024):
        ctx = b.new_context(viewport={"width": w, "height": 900}); pg = ctx.new_page(); errs = []
        pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None); pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto(f"{BASE}/#/overview"); pg.wait_for_selector("main h1"); pg.wait_for_timeout(800)
        check(pg.evaluate("document.documentElement.scrollWidth <= innerWidth"), f"{w} no h-scroll")
        if w >= 1100:
            check(abs(W(pg) - 232) < 2, f"{w} expanded 232")
            pg.click("button[aria-label='Collapse sidebar']"); pg.wait_for_timeout(400); check(abs(W(pg) - 68) < 2, f"{w} rail 68")
            pg.screenshot(path=str(OUT / f"rail-{w}.png"))
            pg.reload(); pg.wait_for_selector("main h1"); pg.wait_for_timeout(500); check(abs(W(pg) - 68) < 2, f"{w} rail persists")
            pg.keyboard.press("Control+b"); pg.wait_for_timeout(400); check(abs(W(pg) - 232) < 2, f"{w} Ctrl+B expands")
            g = pg.locator("button[aria-controls='sb-g-Library']"); check(g.get_attribute("aria-expanded") == "true", f"{w} group open")
            g.click(); pg.wait_for_timeout(100); check(g.get_attribute("aria-expanded") == "false" and not pg.locator("#sb-g-Library").is_visible(), f"{w} group collapses")
            pg.screenshot(path=str(OUT / f"grp-{w}.png"))
            pg.reload(); pg.wait_for_selector("main h1"); pg.wait_for_timeout(500)
            check(pg.locator("button[aria-controls='sb-g-Library']").get_attribute("aria-expanded") == "false", f"{w} group persists")
            pg.goto(f"{BASE}/#/agents"); pg.wait_for_timeout(500)
            check(pg.locator("button[aria-controls='sb-g-Library']").get_attribute("aria-expanded") == "true", f"{w} active group auto-expands")
            pg.keyboard.press("Control+k"); pg.wait_for_selector("[role=combobox]"); pg.keyboard.type("toggle sidebar"); pg.keyboard.press("Enter"); pg.wait_for_timeout(400)
            check(abs(W(pg) - 68) < 2, f"{w} palette toggle")
            pg.keyboard.press("?"); pg.wait_for_timeout(300); check(pg.locator("text=Toggle sidebar").count() >= 1, f"{w} listed in help"); pg.keyboard.press("Escape")
        else:
            hb = pg.locator("button[aria-label='Open navigation']")
            check(pg.evaluate("document.querySelector('aside').getBoundingClientRect().right <= 0"), "drawer offscreen")
            hb.click(); pg.wait_for_timeout(400); check(W(pg) > 200 and pg.evaluate("document.querySelector('aside').getBoundingClientRect().left >= 0"), "drawer opens")
            check(pg.evaluate("document.querySelector('aside').contains(document.activeElement)"), "focus in drawer")
            pg.screenshot(path=str(OUT / "drawer-1024.png"))
            pg.keyboard.press("Escape"); pg.wait_for_timeout(400); check(pg.evaluate("document.querySelector('aside').getBoundingClientRect().right <= 0"), "esc closes")
            check(pg.evaluate("document.activeElement.getAttribute('aria-label')") == "Open navigation", "focus returns to hamburger")
            pg.keyboard.press("Control+b"); pg.wait_for_timeout(400); check(W(pg) > 200, "Ctrl+B opens drawer")
            pg.mouse.click(900, 500); pg.wait_for_timeout(400); check(pg.evaluate("document.querySelector('aside').getBoundingClientRect().right <= 0"), "backdrop closes")
            hb.click(); pg.wait_for_timeout(300); pg.click("aside a[href$='/settings']"); pg.wait_for_timeout(500)
            check("/settings" in pg.url and pg.evaluate("document.querySelector('aside').getBoundingClientRect().right <= 0"), "nav closes drawer")
        check(pg.evaluate("document.documentElement.scrollWidth <= innerWidth"), f"{w} no h-scroll after")
        check(not errs, f"{w} no console errors {errs}")
        ctx.close()
    b.close()
print("FAILS", fails); sys.exit(1 if fails else 0)
