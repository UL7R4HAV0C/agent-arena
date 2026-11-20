"""V-3 scenario D: Label page (GET only, any POST fails the check) + Playground: exactly ONE real compare exchange (bb-v0 vs newest candidate) through UI->nginx->arena."""
import json, sys, time
from playwright.sync_api import sync_playwright
sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent))
from v3_lib import *
LOG = []; issues = []

def vget(page, slot): return page.locator(f"button[aria-label='Version {slot}'] span").first.inner_text().strip()
def vopts(page, slot):
    page.click(f"button[aria-label='Version {slot}']"); page.wait_for_selector("[role=option]")
    ids = page.eval_on_selector_all("[role=option]", "o=>o.map(x=>x.querySelector('span.font-mono').innerText.trim())"); page.keyboard.press("Escape"); return ids
def vset(page, slot, vid):
    page.click(f"button[aria-label='Version {slot}']"); page.fill("input[aria-label='Search versions']", vid)
    page.locator("[role=option]").filter(has=page.locator(f"span.font-mono:text-is('{vid}')")).first.click()

def log(*a):
    s = f"[{time.strftime('%H:%M:%S')}] " + " ".join(str(x) for x in a); print(s, flush=True); LOG.append(s)
def issue(m): log("ISSUE:", m); issues.append(m)
_, ags = api("/agents"); newest = max(ags, key=lambda a: a["created_at"])["id"]; log("newest candidate:", newest)
with sync_playwright() as p:
    b = p.chromium.launch(); ctx = b.new_context(viewport={"width": 1280, "height": 900}); ctx.set_default_timeout(20000)
    page = ctx.new_page(); W = Watch(page, "D")
    goto(page, "label", wait="text=Label and calibrate", settle=2000); shot(page, "d-label", full=True)
    log("label text:", page.locator("main").inner_text()[:600].replace("\n", " | "))
    h, sw, cw = hscroll(page); log("label hscroll", h, sw, cw)
    page.goto(f"{BASE}/#/playground"); page.wait_for_selector("dl[aria-label='Account facts']"); page.wait_for_timeout(800)
    vset(page, "A", "bb-v0")
    page.click("button:has-text('Compare')"); page.wait_for_selector("button[aria-label='Version B']")
    vset(page, "B", newest); page.wait_for_timeout(600)
    shot(page, "d-play-before")
    page.fill("textarea", "Hello, who is this?")
    with page.expect_response(lambda r: "/playground/chat" in r.url and r.request.method == "POST", timeout=120000) as ri:
        page.press("textarea", "Enter")
    r1 = ri.value; log("chat POST", r1.status)
    for _ in range(240):
        if page.locator("[role=log] .whitespace-pre-wrap").count() >= 4 or page.locator(".banner-in").count(): break
        page.wait_for_timeout(500)
    page.wait_for_timeout(1500); shot(page, "d-play-after", full=True)
    log("replies:", [t[:200] for t in page.locator("[role=log]").all_inner_texts()])
    posts = [x for x in W.posts if "playground/chat" in x[1]]; log("chat posts:", posts, "all posts:", W.posts)
    if len(posts) != 2 or any(x[2] != 200 for x in posts): issue(f"chat posts {posts}")
    non_chat = [x for x in W.posts if "playground/chat" not in x[1]]; log("non-chat posts:", non_chat)
    W.dump("d")
    for x in W.console + W.net: issue(f"[D] {x}")
    ctx.close(); b.close()
json.dump({"issues": issues, "log": LOG}, open(OUT / "d.json", "w"), indent=1); log("ISSUES", issues)
