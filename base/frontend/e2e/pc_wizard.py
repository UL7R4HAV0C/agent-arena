"""P-C: New run wizard against the real API (agents, personas, suites, POST /agents) with POST /runs, /targets, /probe mocked.
Usage: python pc_wizard.py [base_url] [out_dir]"""
import sys, json, pathlib, time
from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5174"
OUT = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/pc"); OUT.mkdir(parents=True, exist_ok=True)
fails = []
posted = {}

def j(route, status, body):
    route.fulfill(status=status, content_type="application/json", body=json.dumps(body))

with sync_playwright() as p:
    b = p.chromium.launch()
    for w in (1280, 1024):
        ctx = b.new_context(viewport={"width": w, "height": 900}); page = ctx.new_page()
        errs = []
        page.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: errs.append(str(e)))
        mode = {"runs": "ok"}
        def runs(route):
            req = route.request
            if req.method == "POST":
                posted["run"] = req.post_data_json
                if mode["runs"] == "active": return j(route, 409, {"error": {"code": "RUN_ACTIVE", "message": "another run is active; stop it or wait for it to finish"}})
                if mode["runs"] == "killed": return j(route, 503, {"error": {"code": "KILLED", "message": "the kill switch is set; resume before starting a run"}})
                return j(route, 201, {"run_id": "11111111-1111-1111-1111-111111111111"})
            return j(route, 200, {"items": []})  # never depend on (or touch) a real active run
        page.route("**/api/runs", runs)
        def targets(route):
            req = route.request
            if req.method == "POST": 
                d = req.post_data_json
                if "localhost" in d["base_url"] or "127." in d["base_url"]: return j(route, 400, {"error": {"code": "SSRF_BLOCKED", "message": "address 127.0.0.1 is loopback"}})
                return j(route, 201, d)
            return route.fallback()
        page.route("**/api/targets", targets)
        page.route("**/api/targets/*/probe", lambda r: j(r, 200, {"ok": True, "reply": "Hi, this is the demo bot. How can I help?", "latency_ms": 412, "tool_trace_seen": False}))
        page.route("**/api/versions", lambda r: j(r, 201, {"id": "partner-07-v0"}) if r.request.method == "POST" else r.fallback())

        def agents(route):
            req = route.request
            if req.method == "POST":
                d = req.post_data_json
                if d["id"] == "zz-ui-conflict": return j(route, 409, {"error": {"code": "AGENT_EXISTS", "message": "agent zz-ui-conflict already exists"}})
                if d["id"] == "zz-ui-bad": return j(route, 422, {"error": {"code": "INVALID_PROMPT", "message": "unknown tool 'x'; prompt must keep rule R1"}})
            return route.fallback()
        page.route("**/api/agents", agents)
        page.goto(f"{BASE}/#/new"); page.wait_for_selector("main h1"); page.wait_for_selector("text=bb-v0"); page.wait_for_timeout(900)
        page.screenshot(path=str(OUT / f"new-1a-{w}.png"))
        page.click("button[aria-pressed]:has-text('bb-v0')"); page.wait_for_selector("pre[aria-label^='System prompt']"); page.wait_for_timeout(500)
        page.screenshot(path=str(OUT / f"new-1a-selected-{w}.png"), full_page=True)

        if w == 1280:
            page.click("button:has-text('Paste a prompt')"); page.wait_for_timeout(300)
            page.fill("input[placeholder='my-bot-v1']", "bad id!"); page.screenshot(path=str(OUT / "new-1b-invalid.png"))
            page.fill("input[placeholder='my-bot-v1']", "zz-ui-conflict")
            page.fill("textarea", "You are {{agent_name}} from {{lender_name}}. Be polite. " * 6)
            page.wait_for_timeout(200)
            page.click("button:has-text('Create agent')"); page.wait_for_selector("text=Already exists"); page.wait_for_timeout(300)
            page.screenshot(path=str(OUT / "new-1b-409.png"), full_page=True)
            aid = f"zz-ui-{int(time.time())}"
            page.fill("input[placeholder='my-bot-v1']", aid)
            page.click("button:has-text('Create agent')"); page.wait_for_selector(f"text=created and selected", timeout=90000); page.wait_for_timeout(300)
            page.screenshot(path=str(OUT / "new-1b-created.png"), full_page=True)
            print("created", aid)
            # URL tab
            page.click("button:has-text('Connect a URL')"); page.wait_for_timeout(300)
            page.fill("input[placeholder='partner-07']", "partner-07")
            page.fill("input[placeholder='Partner 07 collections bot']", "Partner 07 bot")
            page.locator("input[placeholder='partner-07']").nth(1).fill("partner-07")
            page.fill("input[placeholder='https://bot.example.com']", "http://127.0.0.1:9000")
            page.click("button:has-text('Register and probe')"); page.wait_for_selector("text=SSRF_BLOCKED"); page.wait_for_timeout(300)
            page.screenshot(path=str(OUT / "new-1c-ssrf.png"), full_page=True)
            page.fill("input[placeholder='partner-07']", "partner-08")
            page.fill("input[placeholder='https://bot.example.com']", "https://bot.example.com")
            page.click("button:has-text('Register and probe')"); page.wait_for_selector("text=connected"); page.wait_for_timeout(300)
            page.screenshot(path=str(OUT / "new-1c-probe.png"), full_page=True)
            page.click("button:has-text('Next: Test configuration')"); page.wait_for_selector("text=Personas"); page.wait_for_timeout(500)
            page.screenshot(path=str(OUT / "new-2-url.png"), full_page=True)
            page.click("button:has-text('Next: Review and start')"); page.wait_for_timeout(400)
            page.screenshot(path=str(OUT / "new-3-url.png"), full_page=True)
            page.click("button:has-text('Start run')"); page.wait_for_function("location.hash==='#/live'"); print("url run body", posted["run"], page.url)
            # back to own agent flow
            page.goto(f"{BASE}/#/live"); page.wait_for_timeout(300); page.goto(f"{BASE}/#/new"); page.reload(); page.wait_for_timeout(500)
            page.wait_for_selector("button[aria-pressed]:has-text('bb-v0')")
            page.click("button[aria-pressed]:has-text('bb-v1.2')") if page.locator("button[aria-pressed]:has-text('bb-v1.2')").count() else page.click("button[aria-pressed]:has-text('bb-v0')")
        page.click("button:has-text('Next: Test configuration')"); page.wait_for_selector("text=Personas"); page.wait_for_timeout(600)
        page.screenshot(path=str(OUT / f"new-2-{w}.png"), full_page=True)
        page.locator("[role=switch][aria-label='Auto-accept patches']").click(); page.wait_for_timeout(300)
        page.screenshot(path=str(OUT / f"new-2-autoaccept-{w}.png"), full_page=True)
        page.locator("[role=switch][aria-label='Auto-accept patches']").click()
        page.locator("input[type=number]").first.fill("99"); page.wait_for_timeout(200)
        assert page.locator("button:has-text('Next: Review and start')").is_disabled(), "invalid rounds must block Next"
        page.locator("input[type=number]").first.fill("2")
        page.click("button:has-text('Next: Review and start')"); page.wait_for_timeout(500)
        page.screenshot(path=str(OUT / f"new-3-{w}.png"), full_page=True)
        mode["runs"] = "active"; page.click("button:has-text('Start run')"); page.wait_for_selector("text=A run is already active"); page.wait_for_timeout(300)
        page.screenshot(path=str(OUT / f"new-3-409-{w}.png"), full_page=True)
        mode["runs"] = "killed"; page.click("button:has-text('Start run')"); page.wait_for_selector("text=Kill switch engaged"); 
        mode["runs"] = "ok"; page.click("button:has-text('Start run')"); page.wait_for_function("location.hash==='#/live'"); print(w, "own run body", posted["run"])
        sw, cw = page.evaluate("[document.documentElement.scrollWidth, document.documentElement.clientWidth]")
        page.goto(f"{BASE}/#/new"); page.wait_for_selector("text=bb-v0"); page.wait_for_timeout(500)
        sw, cw = page.evaluate("[document.documentElement.scrollWidth, document.documentElement.clientWidth]")
        if sw > cw: fails.append(f"{w}: horizontal scroll {sw}>{cw}")
        real = [e for e in errs if "409" not in e and "400" not in e and "503" not in e and "Failed to load resource" not in e]
        fails += [f"{w}: {e}" for e in real]
        ctx.close()
    b.close()
print("FAIL" if fails else "OK", fails)
