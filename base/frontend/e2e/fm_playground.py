"""F-M: Playground (real server), replay hash link, wizard reasons, Settings roles. Usage: python fm_playground.py [base_url]"""
import sys, json, pathlib, urllib.request
from playwright.sync_api import sync_playwright

BASE = next((a for a in sys.argv[1:] if a.startswith("http")), "http://127.0.0.1:8080")
OUT = pathlib.Path("/tmp/arena/fm"); OUT.mkdir(parents=True, exist_ok=True)
fails = []

def vget(page, slot): return page.locator(f"button[aria-label='Version {slot}'] span").first.inner_text().strip()
def vopts(page, slot):
    page.click(f"button[aria-label='Version {slot}']"); page.wait_for_selector("[role=option]")
    ids = page.eval_on_selector_all("[role=option]", "o=>o.map(x=>x.querySelector('span.font-mono').innerText.trim())"); page.keyboard.press("Escape"); return ids
def vset(page, slot, vid):
    page.click(f"button[aria-label='Version {slot}']"); page.fill("input[aria-label='Search versions']", vid)
    page.locator("[role=option]").filter(has=page.locator(f"span.font-mono:text-is('{vid}')")).first.click()

def check(c, m):
    print("ok  " if c else "FAIL", m)
    if not c: fails.append(m)
runs = json.load(urllib.request.urlopen(f"{BASE}/api/runs?limit=20"))["items"]
done = next(r["id"] for r in runs if r["status"] in ("completed", "stopped", "failed") and r.get("events", 1))

with sync_playwright() as p:
    b = p.chromium.launch()
    ctx = b.new_context(viewport={"width": 1440, "height": 900}); page = ctx.new_page(); errs = []; http = []
    page.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
    page.on("pageerror", lambda e: errs.append(str(e)))
    page.on("response", lambda r: http.append((r.request.method, r.url, r.status)) if "/api/playground" in r.url else None)

    # Playground layout + real chat
    page.goto(f"{BASE}/#/playground"); page.wait_for_selector("text=Talk to the agent yourself"); page.wait_for_selector("dl[aria-label='Account facts']")
    chat = page.locator("[role=log]").first.bounding_box(); comp = page.locator("textarea[aria-label='Borrower message']").bounding_box()
    check(chat["width"] > 760, f"chat wider than 760 ({chat['width']:.0f})")
    check(page.locator("text=Attack presets").count() >= 1, "right rail presets")
    check(page.get_by_text("New conversation", exact=True).count() == 1, "single New conversation")
    page.fill("textarea[aria-label='Borrower message']", "Hello, who is this?")
    with page.expect_response(lambda r: "/api/playground/chat" in r.url, timeout=120000): page.keyboard.press("Enter")
    page.wait_for_selector("[role=log] >> text=Hello, who is this?")
    page.wait_for_selector("[aria-label='Conversation A'] >> text=Agent", timeout=120000); page.wait_for_timeout(500)
    check(any(m == "POST" and s == 200 and "chat" in u for m, u, s in http), "chat POST 200")
    page.fill("textarea[aria-label='Borrower message']", "x" * 2000 + " long unbroken text"); 
    # switch version -> confirm
    opts = vopts(page, "A")
    cur = vget(page, "A"); other = next(o for o in opts if o != cur)
    vset(page, "A", other)
    page.wait_for_selector("text=Start a new conversation?")
    page.click("button:has-text('Cancel')")
    check(vget(page, "A") == cur, "cancel keeps version")
    vset(page, "A", other); page.click("button:has-text('Switch and clear')")
    page.wait_for_timeout(800)
    check(vget(page, "A") == other, "confirm switches")
    check("long unbroken" in page.input_value("textarea[aria-label='Borrower message']"), "draft kept")
    check(any(m == "DELETE" and s == 204 for m, u, s in http), f"DELETE 204 {[h for h in http if h[0]=='DELETE']}")
    page.screenshot(path=str(OUT / "playground.png"))
    # error + retry (mock one failure)
    page.fill("textarea[aria-label='Borrower message']", "")
    page.route("**/api/playground/chat", lambda r: r.fulfill(status=502, content_type="application/json", body='{"error":{"code":"AGENT_ERROR","message":"x"}}'))
    page.fill("textarea[aria-label='Borrower message']", "hi again"); page.keyboard.press("Enter")
    page.wait_for_selector("button:has-text('Retry')"); check(True, "inline error with retry")
    page.unroute("**/api/playground/chat")
    page.click("button:has-text('Retry')"); page.wait_for_selector("button:has-text('Retry')", state="detached", timeout=60000); check(True, "retry recovers")

    # replay hash link inside loaded app
    page.goto(f"{BASE}/#/settings"); page.wait_for_timeout(800)
    page.evaluate(f"location.hash='#/overview?run={done}&replay=1'")
    try:
        page.wait_for_selector("[role=slider][aria-label='Replay position']", timeout=15000); check(True, "replay starts on hashchange")
    except Exception:
        check(False, "replay starts on hashchange")

    # wizard reasons (leave the replay first)
    if page.locator("button:has-text('Exit')").count(): page.locator("button:has-text('Exit')").first.click()
    page.goto(f"{BASE}/#/new"); page.wait_for_selector("text=Point the arena")
    check(page.locator("[data-testid=next-why]").count() == 1, "next-why shown on step 1")
    check(page.get_by_role("button", name="Back").count() == 0, "no Back on step 1")

    # settings roles
    page.goto(f"{BASE}/#/settings"); page.wait_for_selector("text=Model roles"); page.wait_for_timeout(1500)
    txt = page.locator("section,div").filter(has_text="Model roles").last.inner_text() if False else page.inner_text("body"); card = txt[txt.index("Model roles"):]; card = card[:card.index("Ledger")] if "Ledger" in card else card[:1500]; check("fake-1" not in card, "no fake-1 in roles table"); print("  roles:", [l for l in txt.split("\n") if "sarvam" in l or "deepseek" in l][:6])
    errs = [e for e in errs if "502" not in e]; check(not errs, f"no console errors {errs}")
    b.close()
print("FAILS", fails); sys.exit(1 if fails else 0)
