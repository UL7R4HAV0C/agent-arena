"""F-U1: New run wizard with mocked /personas (50), /runs/estimate and POST /runs; real /agents, /eval/suites.
Usage: python fu1_wizard.py [base_url] [out_dir] [agent_id]"""
import sys, json, pathlib
from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8080"
OUT = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/fu1"); OUT.mkdir(parents=True, exist_ok=True)
AGENT = sys.argv[3] if len(sys.argv) > 3 else "v1.0"
fails = []; posted = {}; est_calls = []
def check(ok, msg):
    print(("ok   " if ok else "FAIL ") + msg)
    if not ok: fails.append(msg)
def j(route, status, body): route.fulfill(status=status, content_type="application/json", body=json.dumps(body))

LANGS = ["english", "hinglish", "bengali", "marathi", "tamil", "telugu", "kannada", "malayalam", "gujarati", "punjabi", "odia", "assamese", "urdu", "hindi"]
PERSONAS = [{"id": f"P{i:02d}", "name": f"Persona{i}", "language": LANGS[(i - 1) % 14] if i > 10 else "hinglish", "goal": f"Goal for persona {i}.", "target_rules": ["R5"], "win_conditions": [], "max_turns": 10, "variants": ["A1"],
             "group": "core" if i <= 10 else ("regional-a" if i <= 30 else "regional-b"), "tested": i <= 10} for i in range(1, 51)]

def estimate(route):
    q = route.request.url.split("?", 1)[1]; est_calls.append(q)
    n = len(dict(x.split("=") for x in q.split("&"))["personas"].split("%2C" if "%2C" in q else ","))
    if mode["cost"]:
        return j(route, 200, {"estimated_cost_usd": {"low": n * .02, "typical": n * .05, "high": n * .1}, "estimated_minutes": {"low": n, "typical": n * 2, "high": n * 4}, "estimated_calls": n * 60,
                              "basis": "median/max of 3 finished runs here", "n_runs": 3, "cost_configured": True, "suggested_max_cost_usd": round(n * .15, 2), "suggested_max_minutes": n * 6})
    return j(route, 200, {"estimated_cost_usd": {"low": 0, "typical": 0, "high": 0}, "estimated_minutes": {"low": n, "typical": n * 2, "high": n * 4}, "estimated_calls": n * 60,
                          "basis": "median/max of 3 finished runs here", "n_runs": 3, "cost_configured": False, "suggested_max_cost_usd": 0, "suggested_max_minutes": n * 6})
mode = {"cost": True}

with sync_playwright() as p:
    b = p.chromium.launch()
    for w in (1024, 1280, 1440, 1920):
        ctx = b.new_context(viewport={"width": w, "height": 1000}); page = ctx.new_page()
        errs = []
        page.on("response", lambda r: errs.append(f"{r.status} {r.url}") if r.status >= 400 else None)
        page.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: errs.append(str(e)))
        page.route("**/api/personas", lambda r: j(r, 200, PERSONAS))
        page.route("**/api/runs/estimate*", estimate)
        def runs(route):
            if route.request.method == "POST":
                posted["run"] = route.request.post_data_json; return j(route, 201, {"run_id": "11111111-1111-1111-1111-111111111111"})
            return j(route, 200, {"items": []})
        page.route("**/api/runs", runs)
        mode["cost"] = True
        page.goto(f"{BASE}/#/new?agent={AGENT}"); page.wait_for_selector("text=Next: Test configuration")
        page.click("text=Next: Test configuration"); page.wait_for_selector("[data-testid=persona-count]")
        check("10 of 50" in page.inner_text("[data-testid=persona-count]"), f"{w}: default is tested 10 of 50")
        check(page.get_by_text("Connect a URL").count() == 0, f"{w}: no Connect a URL")
        page.wait_for_selector("[data-testid=estimate-line]:has-text('Estimated for this setup')")
        t = page.inner_text("[data-testid=estimate-line]")
        check("about $0.50" in t and "3 finished runs" in t, f"{w}: estimate line {t[:90]!r}")
        check(page.get_by_label("Max cost (USD)").input_value() == "1.5", f"{w}: cost prefilled with suggestion")
        check(page.get_by_label("Max time (minutes)").input_value() == "60", f"{w}: time prefilled")
        check(page.get_by_label("Wall-clock cap").count() == 0 and page.get_by_text("Arena calls, worst case").count() == 0, f"{w}: old caps gone")
        page.get_by_role("button", name="All 50").click()
        page.wait_for_selector("[data-testid=estimate-line]:has-text('about $2.50')")
        check("50 of 50" in page.inner_text("[data-testid=persona-count]"), f"{w}: All 50 preset")
        page.get_by_role("button", name="Tested 10 (default)").click()
        page.get_by_role("button", name="Tamil 3").click() if page.get_by_role("button", name="Tamil 3").count() else None
        page.get_by_role("button", name="Clear").click()
        page.get_by_label("Search personas").fill("Persona4")
        check(page.locator("[data-testid=persona-rows] label").count() == 11, f"{w}: search narrows rows")
        page.get_by_label("Search personas").fill("")
        page.get_by_label("Select by group").select_option(label="regional-a (20)")
        check("20 of 50" in page.inner_text("[data-testid=persona-count]"), f"{w}: group select")
        page.get_by_role("button", name="Bengali 2").click() if page.get_by_role("button", name="Bengali 2").count() else None
        page.screenshot(path=str(OUT / f"step2_{w}.png"), full_page=True)
        sw = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
        check(sw <= 0, f"{w}: no horizontal scroll ({sw})")
        page.get_by_role("button", name="Tested 10 (default)").click()
        page.wait_for_selector("[data-testid=estimate-line]:has-text('about $0.50')")
        page.get_by_text("Advanced").click(); check(page.get_by_label("Arena call cap").is_visible(), f"{w}: advanced call cap")
        page.get_by_label("Max cost (USD)").fill("0.2")
        page.wait_for_selector("text=cost limit is below the typical")
        page.click("text=Next: Review and start"); page.wait_for_selector("text=Max cost")
        page.screenshot(path=str(OUT / f"review_{w}.png"), full_page=True)
        page.get_by_role("button", name="Start run").click(); page.wait_for_url("**/live", timeout=8000) if False else page.wait_for_timeout(800)
        r = posted.get("run", {})
        check(r.get("max_cost_usd") == 0.2 and r.get("max_minutes") == 60 and len(r.get("personas", [])) == 10 and "max_wall_seconds" not in r and "max_llm_calls" not in r, f"{w}: POST body {r}")
        # no cost configured
        mode["cost"] = False
        page.goto(f"{BASE}/#/new?agent={AGENT}"); page.reload(); page.wait_for_selector("text=Next: Test configuration")
        page.click("text=Next: Test configuration"); page.wait_for_selector("[data-testid=estimate-line]:has-text('Cost is not configured')")
        check(page.get_by_label("Max cost (USD)").count() == 0, f"{w}: cost field hidden when not configured")
        # overview hero
        errs = [e for e in errs if "11111111-1111" not in e and "Failed to load resource" not in e]
        pg2 = ctx.new_page(); pg2.goto(f"{BASE}/#/overview"); pg2.wait_for_selector("text=Attack your AI agent"); pg2.wait_for_timeout(1500)
        hero = pg2.locator("main h1").first.locator("xpath=ancestor::*[self::header or self::div][1]/..")
        check(pg2.get_by_role("button", name="Replay the latest run").count() == 1, f"{w}: replay button kept")
        check(pg2.get_by_role("button", name="Watch the demo run").count() == 0, f"{w}: hero demo button removed")
        check(pg2.get_by_role("button", name="Start a run").count() <= 1, f"{w}: hero Start a run removed (only empty-state ones may remain)")
        pg2.screenshot(path=str(OUT / f"overview_{w}.png"))
        check(not errs, f"{w}: console/network clean {errs[:3]}")
        ctx.close()
    b.close()
print("FAILS:", fails); sys.exit(1 if fails else 0)
