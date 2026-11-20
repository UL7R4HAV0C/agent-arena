"""Demo mode on an EMPTY backend: every /api/** request is answered 404 (and counted, demo mode must send none).
Flow: empty-state card -> 'Watch the demo run' -> walk every page at 1280 and 1920 (console errors, horizontal scroll,
'not in the recording' / error states, read-only writes) -> exit demo.
Usage (WSL): /home/pv76/.pyenv/versions/3.11.9/bin/python base/frontend/e2e/fs_demo.py [base_url] [out_dir]"""
import sys, pathlib
from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8080"
OUT = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/fs-demo"); OUT.mkdir(parents=True, exist_ok=True)
ROUTES = ["overview", "new", "live", "arena", "findings", "decision", "result", "report", "label", "agents", "prompts", "playground", "compare", "versions", "analytics", "settings"]
BAD_TEXT = ["Not in the demo recording", "Could not load", "Could not compare", "Cannot reach run", "API offline", "Something went wrong"]
fails, api_hits = [], []

with sync_playwright() as p:
    b = p.chromium.launch()
    for w in (1280, 1920):
        ctx = b.new_context(viewport={"width": w, "height": 900})
        page = ctx.new_page()
        errs = []
        page.on("console", lambda m: errs.append(f"console.{m.type}: {m.text}") if m.type == "error" else None)
        page.on("pageerror", lambda e: errs.append(f"pageerror: {e}"))
        def empty(route):
            api_hits.append((w, route.request.method, route.request.url))
            route.fulfill(status=404, content_type="application/json", body='{"detail":"Not Found"}')
        page.route("**/api/**", empty)
        if w == 1280:
            page.goto(f"{BASE}/#/overview"); page.wait_for_selector("main h1"); page.wait_for_timeout(1500)
            if not page.get_by_text("No runs yet").first.is_visible(): fails.append("empty state card missing")
            page.screenshot(path=str(OUT / "empty-state.png"))
            api_hits.clear()
        page.goto(f"{BASE}/#/overview")
        page.evaluate("localStorage.clear()")
        page.reload(); page.wait_for_selector("main h1"); page.wait_for_timeout(800)
        page.get_by_role("button", name="Watch the demo run").first.click()
        page.wait_for_selector("text=DEMO DATA", timeout=15000)
        api_hits.clear()
        for r in ROUTES:
            errs.clear()
            page.goto(f"{BASE}/#/{r}"); page.wait_for_selector("main h1", timeout=15000); page.wait_for_timeout(2000)
            if r in ("findings", "arena", "result", "report"): page.wait_for_timeout(1500)
            txt = page.inner_text("body")
            for t in BAD_TEXT:
                if t in txt: fails.append(f"{w} /{r}: page shows '{t}'")
            if "DEMO DATA" not in txt: fails.append(f"{w} /{r}: demo chip missing")
            sw, cw = page.evaluate("[document.documentElement.scrollWidth, document.documentElement.clientWidth]")
            if sw > cw: fails.append(f"{w} /{r}: horizontal scroll {sw}>{cw}")
            fails += [f"{w} /{r}: {e}" for e in errs]
            page.screenshot(path=str(OUT / f"{r}-{w}.png"))
        # replay
        errs.clear()
        page.goto(f"{BASE}/#/overview"); page.wait_for_selector("main h1"); page.wait_for_timeout(1500)
        page.get_by_role("button", name="Replay the latest run").click(); page.wait_for_timeout(4000)
        if "recorded events" not in page.inner_text("body") and page.locator("[aria-label*=eplay]").count() == 0: fails.append(f"{w}: replay did not start")
        page.screenshot(path=str(OUT / f"replay-{w}.png"))
        fails += [f"{w} replay: {e}" for e in errs]
        # sample content checks
        page.goto(f"{BASE}/#/findings"); page.wait_for_timeout(2500)
        if len(page.inner_text("main")) < 400: fails.append(f"{w} findings looks empty")
        if w == 1280:
            page.goto(f"{BASE}/#/new"); page.wait_for_timeout(1500)
            # exit demo
        page.goto(f"{BASE}/#/overview"); page.wait_for_selector("text=DEMO DATA")
        bad = [h for h in api_hits if h[1] != "GET" or True]
        if bad: fails.append(f"{w}: demo mode sent {len(bad)} /api requests, e.g. {bad[0]}")
        api_hits.clear()
        page.get_by_role("button", name="Exit demo").click(); page.wait_for_timeout(1500)
        if page.get_by_text("DEMO DATA").count(): fails.append(f"{w}: Exit demo did not leave demo mode")
        if not page.get_by_text("No runs yet").first.is_visible(): fails.append(f"{w}: empty state not shown after exit")
        ctx.close()
    b.close()
if fails:
    print("FAIL"); [print(" -", f) for f in fails]; sys.exit(1)
print("OK: demo mode clean on an empty backend at 1280 and 1920; screenshots in", OUT)
