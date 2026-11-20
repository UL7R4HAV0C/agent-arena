"""F-K: presenter mode gone, Overview chart animates (replay), Agents page + Overview card, New run prompt edit (POST /agents and POST /runs mocked).
Fails on any console error. Usage: python base/frontend/e2e/fk_flow.py [base_url] [out_dir]"""
import sys, pathlib, json
from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8080"
OUT = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/fk"); OUT.mkdir(parents=True, exist_ok=True)
fails = []
def check(c, m):
    if not c: fails.append(m); print("FAIL", m)

with sync_playwright() as p:
    b = p.chromium.launch()
    ctx = b.new_context(viewport={"width": 1280, "height": 900}); page = ctx.new_page()
    errs = []
    page.on("console", lambda m: errs.append(m.text) if m.type == "error" or "Content Security Policy" in m.text else None)
    page.on("response", lambda r: print("HTTP", r.status, r.url) if r.status >= 400 else None)
    page.on("pageerror", lambda e: errs.append(str(e)))
    posts = {"agents": [], "runs": []}
    def mock_agents(route):
        if route.request.method == "POST":
            body = route.request.post_data_json; posts["agents"].append(body)
            route.fulfill(status=201, content_type="application/json", body=json.dumps({"id": body["id"], "parent_id": body.get("parent_id"), "origin": "manual", "status": "candidate", "system_prompt": body["system_prompt"], "guardrails": {}, "tool_policy": {}, "meta": {}, "config_hash": "x", "words": 5, "tools": [], "change_log": [], "template_vars": []}))
        else: route.continue_()
    def mock_runs(route):
        if route.request.method == "POST":
            posts["runs"].append(route.request.post_data_json)
            route.fulfill(status=201, content_type="application/json", body=json.dumps({"run_id": "22222222-2222-4222-8222-222222222222"}))
        else: route.continue_()
    page.route("**/api/agents", mock_agents); page.route("**/api/runs", mock_runs)

    # 1. presenter is gone
    page.goto(f"{BASE}/#/overview"); page.wait_for_selector(".wf-node"); page.wait_for_timeout(1200)
    check(page.locator("button[aria-label='Presenter mode']").count() == 0, "no presenter button")
    page.keyboard.press("p"); page.wait_for_timeout(200)
    check(not page.evaluate("document.documentElement.hasAttribute('data-presenter')"), "P does nothing")
    check(page.evaluate("localStorage.getItem('aa.presenter')") is None, "no presenter storage key")
    page.keyboard.press("Control+k"); page.wait_for_selector("[role=combobox]"); page.keyboard.type("presenter"); page.wait_for_timeout(200)
    check(page.locator("[role=option]").count() == 0, "no presenter palette entry"); page.keyboard.press("Escape")
    # replay animates the chart: node state signature changes over time
    sig = lambda: page.evaluate("[...document.querySelectorAll('.wf-node')].map(n => n.className + n.getAttribute('data-state')).join('|')")
    s0 = sig(); page.get_by_role("button", name="Replay the latest run").click(); sigs = {s0}
    for _ in range(25):
        page.wait_for_timeout(700); sigs.add(sig())
    check(len(sigs) >= 3, f"chart animates during replay ({len(sigs)} distinct states)")
    page.screenshot(path=str(OUT / "overview-replay.png"))
    check(page.locator("text=Agents").first.count() > 0 and page.locator("section:has-text('any origin'), div:has-text('any origin')").count() > 0, "overview agents card")

    # 3. agents page
    page.goto(f"{BASE}/#/agents"); page.wait_for_selector("article[aria-label^='Agent ']"); page.wait_for_timeout(500)
    n = page.locator("article[aria-label^='Agent ']").count(); check(n >= 1, f"agent cards ({n})")
    check("zz-" not in page.inner_text("main"), "no zz- ids")
    check(page.locator("nav[aria-label=Primary] a[href$='/agents']").count() == 1, "Agents in nav")
    first = page.locator("article[aria-label^='Agent ']").first
    for t in ("New run with this agent", "Open in Playground", "Versions"): check(first.get_by_role("link", name=t).count() == 1, f"action {t}")
    page.screenshot(path=str(OUT / "agents.png"))
    first.get_by_role("link", name="New run with this agent").click(); page.wait_for_selector("text=Selected:")
    check("agent=" in page.url, "agent preselected in url")

    # 2. new run edit
    page.goto(f"{BASE}/#/new"); page.wait_for_selector("[aria-label='Agents in the database']")
    page.locator("[aria-label='Agents in the database'] button").filter(has=page.locator("div.font-bold", has_text=__import__("re").compile(r"^bb-v0$"))).first.click()
    page.get_by_role("button", name="Edit prompt before running").click(); page.wait_for_selector("textarea")
    ta = page.locator("textarea").first; old = ta.input_value(); ta.fill(old + "\nAlways greet the borrower by name.")
    page.get_by_label("Change note").fill("greet by name"); page.wait_for_timeout(300)
    check(page.locator("text=Always greet the borrower by name.").count() >= 1, "diff shows added line")
    page.screenshot(path=str(OUT / "edit-open.png"))
    page.get_by_role("button", name="Use this edit").click()
    check("bb-v0 → bb-v0-edit" in page.inner_text("main") or "bb-v0-edit" in page.inner_text("main"), "edit chip + suggested id")
    page.get_by_role("button", name="Next: Test configuration").click(); page.get_by_role("button", name="Next: Review and start").click()
    page.wait_for_selector("text=Version used"); txt = page.inner_text("main")
    check("bb-v0-edit" in txt and "created from" in txt and "greet by name" in txt, "review shows version + note")
    check(page.locator("text=Prompt edit").count() >= 1, "review shows diff card")
    page.screenshot(path=str(OUT / "review-edit.png"))
    real_errs = list(errs)  # after Start the mocked run id 404s on /live, which is expected
    page.get_by_role("button", name="Start run").click(); page.wait_for_timeout(800)
    a = posts["agents"]; r = posts["runs"]
    check(len(a) == 1 and a[0]["id"] == "bb-v0-edit" and a[0]["parent_id"] == "bb-v0" and a[0]["label"] == "greet by name" and a[0]["system_prompt"].endswith("by name."), f"POST /agents body {a}")
    check(len(r) == 1 and r[0]["start_version"] == "bb-v0-edit", f"run starts from the new version {r}")
    # URL tab note
    page.goto(f"{BASE}/#/new"); page.get_by_text("Connect a URL", exact=True).click()
    check(page.locator("text=Prompt editing is not available").count() == 1, "URL mode says editing n/a")

    check(not real_errs, f"console errors: {real_errs}")
    b.close()
print("FAILS:", fails) if fails else print("OK")
sys.exit(1 if fails else 0)
