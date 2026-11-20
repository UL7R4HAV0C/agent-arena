"""F-J: command palette, shortcuts help, presenter mode, notifications (mocked run transitions). Fails on any console error / CSP violation.
Usage: /home/pv76/.pyenv/versions/3.11.9/bin/python base/frontend/e2e/fj_ui.py [base_url] [out_dir]"""
import sys, pathlib, json
from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8080"
OUT = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/fj-ui"); OUT.mkdir(parents=True, exist_ok=True)
fails = []
def check(c, m):
    if not c: fails.append(m); print("FAIL", m)

with sync_playwright() as p:
    b = p.chromium.launch()
    for w in (1280, 1024):
        ctx = b.new_context(viewport={"width": w, "height": 900})
        page = ctx.new_page()
        errs = []
        page.add_init_script("window.__perm=0; if (window.Notification) { const o = Notification.requestPermission.bind(Notification); Notification.requestPermission = function(){ window.__perm++; return o(); }; }")
        page.on("console", lambda m: errs.append(m.text) if m.type == "error" or "Content Security Policy" in m.text else None)
        page.on("pageerror", lambda e: errs.append(str(e)))
        page.goto(f"{BASE}/#/overview"); page.wait_for_selector("main h1"); page.wait_for_timeout(1200)
        # palette
        page.keyboard.press("Control+k")
        page.wait_for_selector("[role=combobox]")
        check(page.evaluate("document.activeElement.getAttribute('role')") == "combobox", "palette input focused")
        page.screenshot(path=str(OUT / f"palette-{w}.png"))
        n_opts = page.locator("[role=option]").count(); check(n_opts > 12, f"palette lists pages+actions ({n_opts})")
        page.keyboard.press("Tab"); check(page.evaluate("document.activeElement.getAttribute('role')") == "combobox", "focus trapped")
        page.wait_for_timeout(150); page.keyboard.type("settings"); page.keyboard.press("Enter")
        page.wait_for_timeout(400); check("/settings" in page.url, "palette navigates to settings")
        page.keyboard.press("Control+k"); page.wait_for_selector("[role=combobox]"); page.wait_for_timeout(150); page.keyboard.type("zzzzqq")
        page.wait_for_timeout(200); check(page.locator("text=Nothing matches").count() == 1, "empty palette state")
        page.keyboard.press("Escape"); page.wait_for_timeout(200); check(page.locator("[role=combobox]").count() == 0, "esc closes palette")
        # run + agent entries come from the real lists
        page.keyboard.press("Control+k"); page.wait_for_selector("[role=combobox]"); page.wait_for_timeout(150); page.keyboard.type("completed")
        page.wait_for_timeout(300); check(page.locator("[role=option]").count() >= 1, "recent run entries present")
        page.keyboard.press("Escape")
        # go shortcuts
        page.keyboard.press("g"); page.keyboard.press("n"); page.wait_for_timeout(300); check("/new" in page.url, "g n -> new run")
        page.keyboard.press("g"); page.keyboard.press("o"); page.wait_for_timeout(300); check("/overview" in page.url, "g o -> overview")
        # help
        page.keyboard.press("?"); page.wait_for_selector("[aria-label='Keyboard shortcuts']")
        page.screenshot(path=str(OUT / f"help-{w}.png"))
        page.keyboard.press("Escape"); page.wait_for_timeout(200)
        # presenter
        page.keyboard.press("p"); page.wait_for_timeout(500)
        check(page.evaluate("document.documentElement.hasAttribute('data-presenter')"), "presenter on")
        check(page.evaluate("localStorage.getItem('aa.presenter')") == "1", "presenter persisted")
        sw, cw = page.evaluate("[document.documentElement.scrollWidth, document.documentElement.clientWidth]")
        check(sw <= cw, f"{w}: no h-scroll in presenter overview ({sw}>{cw})")
        check(page.locator("nav[aria-label=Primary] a[href$='/settings']").count() == 0, "settings hidden in presenter")
        check(page.locator(".wf-node").count() > 0, "chart visible in presenter")
        page.screenshot(path=str(OUT / f"presenter-overview-{w}.png"))
        for r in ("new", "live", "findings", "prompts"):
            page.goto(f"{BASE}/#/{r}"); page.wait_for_selector("main h1"); page.wait_for_timeout(800)
            sw, cw = page.evaluate("[document.documentElement.scrollWidth, document.documentElement.clientWidth]")
            check(sw <= cw, f"{w}: no h-scroll in presenter /{r} ({sw}>{cw})")
        page.screenshot(path=str(OUT / f"presenter-prompts-{w}.png"))
        page.reload(); page.wait_for_selector("main h1"); check(page.evaluate("document.documentElement.hasAttribute('data-presenter')"), "presenter survives reload")
        page.click("button[aria-label='Presenter mode']"); page.wait_for_timeout(200)
        check(not page.evaluate("document.documentElement.hasAttribute('data-presenter')"), "header button toggles off")
        # typing in a field must not trigger shortcuts
        page.goto(f"{BASE}/#/new"); page.wait_for_selector("main h1")
        inp = page.locator("main input[type=text], main textarea").first
        if inp.count():
            inp.click(); page.keyboard.type("pg"); check(not page.evaluate("document.documentElement.hasAttribute('data-presenter')"), "typing p does not toggle presenter")
        # notifications: mock /runs transitions
        state = {"status": "running"}
        run = {"id": "11111111-1111-4111-8111-111111111111", "status": "running", "start_version": "bb-v0", "current_version": "bb-v0", "promoted_version": None, "current_round": 1, "stage": "baseline", "started_at": "2026-11-20T10:00:00Z", "ended_at": None}
        def runs(route):
            route.fulfill(json={"items": [{**run, "status": state["status"]}]})
        page.route("**/api/runs*", runs)
        page.route("**/api/runs/11111111-1111-4111-8111-111111111111", lambda r: r.fulfill(json={**run, "status": state["status"], "config": {"rounds": 1, "attempts": 1, "parallel": 1, "start_version": "bb-v0"}, "rounds": [], "campaign_ids": {}, "calls_used": 0, "calls_cap": 0, "pending_decision": None, "error": None, "summary": None}))
        page.route("**/api/runs/11111111-1111-4111-8111-111111111111/events**", lambda r: r.fulfill(json={"events": [], "last_id": 0}))
        page.route("**/api/runs/11111111-1111-4111-8111-111111111111/stream**", lambda r: r.fulfill(status=200, content_type="text/event-stream", body=": ok\n\n"))
        page.evaluate("localStorage.setItem('aa.activeRun', '11111111-1111-4111-8111-111111111111')")
        page.goto(f"{BASE}/#/live"); page.reload(); page.wait_for_selector("main h1"); page.wait_for_timeout(2500)
        check(page.locator("[role=status]:has-text('needs your decision')").count() == 0, "no toast on first sight")
        state["status"] = "awaiting_decision"
        page.wait_for_selector("[role=status]:has-text('needs your decision')", timeout=20000)
        check(page.title().startswith("(1) "), f"title badge ({page.title()})")
        page.screenshot(path=str(OUT / f"toast-{w}.png"))
        state["status"] = "completed"
        page.wait_for_selector("[role=status]:has-text('finished')", timeout=20000)
        page.wait_for_timeout(300)
        check(not page.title().startswith("("), f"badge cleared ({page.title()})")
        # kill switch change
        kill = {"killed": False}
        page.route("**/api/admin/status", lambda r: r.fulfill(json={"killed": kill["killed"], "llm_mode": "live"}))
        page.wait_for_timeout(9000); kill["killed"] = True
        page.wait_for_selector("[role=status]:has-text('Kill switch engaged')", timeout=20000)
        check(page.evaluate("window.__perm") == 0, "permission never requested without a click")
        # replay mode: no toasts
        for e in errs: check(False, f"{w}: console: {e}")
        ctx.close()
    b.close()
print("FAIL" if fails else "OK", fails)
sys.exit(1 if fails else 0)
