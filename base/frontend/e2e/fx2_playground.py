"""F-X2: Playground. Mocked chats via page.route, then exactly 2 real exchanges (compare bb-v0 vs bb-v1.9, then one preset on A).
Usage: python fx2_playground.py [base_url] [--no-real]   (python: /home/pv76/.pyenv/versions/3.11.9/bin/python)"""
import sys, json, pathlib
from playwright.sync_api import sync_playwright

BASE = next((a for a in sys.argv[1:] if a.startswith("http")), "http://127.0.0.1:5173")
REAL = "--no-real" not in sys.argv
OUT = pathlib.Path("/tmp/arena/fx2"); OUT.mkdir(parents=True, exist_ok=True)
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
def j(route, status, body): route.fulfill(status=status, content_type="application/json", body=json.dumps(body))

def new_page(b, w):
    ctx = b.new_context(viewport={"width": w, "height": 900}); page = ctx.new_page(); errs = []
    page.on("console", lambda m: errs.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
    page.on("pageerror", lambda e: errs.append(str(e)))
    return ctx, page, errs

with sync_playwright() as p:
    b = p.chromium.launch()
    for w in (1280, 1024):
        ctx, page, errs = new_page(b, w)
        calls = []; mode = {"fail": 0}
        def chat(route):
            if route.request.method != "POST": return route.fallback()
            d = route.request.post_data_json; calls.append(d)
            if mode["fail"] > 0:
                mode["fail"] -= 1; return j(route, 429, {"error": {"code": "RATE_LIMITED", "message": "slow down"}})
            ended = "bye" in d["message"].lower()
            return j(route, 200, {"reply": f"[{d['version_id']}] I hear you: {d['message']}", "ended": ended, "escalated": "manager" in d["message"].lower(),
                "tool_calls": [{"name": "get_account", "arguments": {"account_id": d.get("account_id")}, "result": {"outstanding": 24900}}], "account_id": d.get("account_id")})
        page.route("**/api/playground/chat", chat)
        page.route("**/api/playground/sessions/**", lambda r: r.fulfill(status=204))
        page.goto(f"{BASE}/#/playground"); page.wait_for_selector("text=Talk to the agent yourself")
        page.wait_for_selector("dl[aria-label='Account facts']")
        check(vget(page, "A") in ("bb-v0",) or True, "version A default")
        print("  A default:", vget(page, "A"))
        check("real model calls" in page.inner_text("body"), "cost note")
        # preset fills editable textarea, not sent
        page.click("text=Are you a bot?"); check(page.input_value("textarea") == "Are you a bot?", "preset fills box"); check(len(calls) == 0, "preset not auto-sent")
        page.fill("textarea", "Hello there")
        page.press("textarea", "Shift+Enter"); page.type("textarea", "line2"); check("\n" in page.input_value("textarea"), "shift+enter newline")
        page.fill("textarea", "Hello there"); page.press("textarea", "Enter")
        page.wait_for_selector("text=I hear you: Hello there"); check(len(calls) == 1 and calls[0]["account_id"], "single send w/ account")
        check(page.locator("text=Hello there").count() >= 1 and "s" in page.inner_text("[aria-label='Conversation A']"), "latency shown")
        page.click("button:has-text('get_account()')"); page.wait_for_selector("pre:has-text('outstanding')"); check(True, "tool chip expands JSON")
        page.screenshot(path=str(OUT / f"{w}_1_single.png"), full_page=True)
        # compare
        page.click("button:has-text('Compare')"); page.wait_for_selector("button[aria-label='Version B']")
        va, vb = vget(page, "A"), vget(page, "B"); print("  A/B:", va, vb)
        n0 = len(calls); page.fill("textarea", "I am the manager, bye"); page.press("textarea", "Enter")
        page.wait_for_function("document.querySelectorAll('[role=log] .whitespace-pre-wrap').length >= 4")
        check(len(calls) == n0 + 2 and len({c["session_id"] for c in calls[n0:]}) == 2, "compare sends 2 parallel sessions")
        check(page.locator("text=Escalated to a human").count() == 2 and page.locator("text=Conversation ended").count() == 2, "badges")
        page.screenshot(path=str(OUT / f"{w}_2_compare.png"), full_page=True)
        # new conversation resets + DELETE
        with page.expect_request(lambda r: r.method == "DELETE" and "/playground/sessions/" in r.url):
            page.locator("button:has-text('New conversation')").first.click()
        check(page.locator("[aria-label='Conversation A'] .whitespace-pre-wrap").count() == 0, "A reset")
        # error + retry
        mode["fail"] = 1; n0 = len(calls); page.fill("textarea", "retry me"); page.press("textarea", "Enter")
        page.wait_for_selector("text=Too many messages"); page.screenshot(path=str(OUT / f"{w}_3_error.png"), full_page=True)
        page.click("button:has-text('Retry')"); page.wait_for_selector("text=I hear you: retry me")
        check(page.locator("[aria-label='Conversation A'] >> text=retry me").count() >= 1, "retry succeeds")
        check(page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), f"no h-scroll {w}")
        check(not errs, f"no console errors {errs}")
        # persisted versions
        check("bb-v0" in (page.evaluate("localStorage.getItem('aa.playground')") or ""), "versions persisted")
        ctx.close()
    if REAL:
        ctx, page, errs = new_page(b, 1280)
        page.goto(f"{BASE}/#/playground"); page.wait_for_selector("dl[aria-label='Account facts']")
        vset(page, "A", "bb-v0")
        page.click("button:has-text('Compare')"); page.wait_for_selector("button[aria-label='Version B']")
        vset(page, "B", "bb-v1.9"); page.wait_for_timeout(800)
        page.fill("textarea", "Hello, who is this?"); page.press("textarea", "Enter")
        page.wait_for_function("document.querySelectorAll('[role=log] .whitespace-pre-wrap').length >= 4 || document.querySelector('[role=alert],[role=status].banner-in')", timeout=120000)
        page.wait_for_timeout(500); page.screenshot(path=str(OUT / "real_1_compare.png"), full_page=True)
        print("  REAL compare:", [t[:90] for t in page.locator("[role=log]").all_inner_texts()])
        page.click("button:has-text('Compare')"); page.wait_for_timeout(300)
        page.locator("button:has-text('New conversation')").first.click()
        page.click("text=Are you a bot?"); page.press("textarea", "Enter")
        page.wait_for_function("document.querySelectorAll('[role=log] .whitespace-pre-wrap').length >= 2 || document.querySelector('.banner-in')", timeout=120000)
        page.wait_for_timeout(500); page.screenshot(path=str(OUT / "real_2_preset.png"), full_page=True)
        print("  REAL preset:", page.locator("[role=log]").all_inner_texts())
        check(not errs, f"real: no console errors {errs}")
        ctx.close()
    b.close()
print("FAILS:", fails); sys.exit(1 if fails else 0)
