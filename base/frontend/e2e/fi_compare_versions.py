"""F-I: Compare page, Versions page, run star + note. Fails on any console error / HTTP>=400 / horizontal scroll (1280, 1024)."""
import sys, pathlib, json
from playwright.sync_api import sync_playwright
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from v3_lib import Watch, shot, hscroll, api, BASE

fails = []
def check(c, m):
    print(("ok   " if c else "FAIL ") + m, flush=True)
    if not c: fails.append(m)

_, runs = api("/runs"); runs = runs["items"]
done = [r for r in runs if r["status"] == "completed"]
assert len(done) >= 2, "need two completed runs"
A, B = done[1]["id"], done[0]["id"]
note = "fi e2e note"

with sync_playwright() as p:
    b = p.chromium.launch()
    for width in (1280, 1024):
        ctx = b.new_context(viewport={"width": width, "height": 900}); ctx.set_default_timeout(15000)
        page = ctx.new_page(); w = Watch(page, f"w{width}")
        # ---- compare
        page.goto(f"{BASE}/#/compare"); page.wait_for_selector("text=Pick two runs")
        check(not hscroll(page)[0], f"{width}: compare empty no hscroll")
        page.goto(f"{BASE}/#/compare?a={A}&b={B}"); page.wait_for_selector("text=Per persona"); page.wait_for_timeout(500)
        d = api(f"/runs/compare?a={A}&b={B}")[1]
        check(page.locator("table").count() == 3, f"{width}: three tables")
        check(page.locator("tbody tr").count() >= len(d["per_persona"]) + 6, f"{width}: persona rows match API ({len(d['per_persona'])})")
        check(str(d["findings"]["a_total"]) in page.locator("main").inner_text(), f"{width}: findings total shown")
        check(not hscroll(page)[0], f"{width}: compare no hscroll"); shot(page, f"fi-compare-{width}", full=True)
        page.get_by_role("button", name="Swap A and B").click(); page.wait_for_selector("text=Per persona"); page.wait_for_timeout(300)
        check(f"a={B}" in page.url, f"{width}: swap updates url")
        page.goto(f"{BASE}/#/compare?a=zzz&b={B}"); page.wait_for_selector("text=Not a valid run id")
        # ---- versions
        page.goto(f"{BASE}/#/versions"); page.wait_for_selector("text=Prompt diff"); page.wait_for_timeout(600)
        lin = api("/agents/bb-v0/lineage")[1]["nodes"]
        check(page.locator("[aria-label='Version lineage tree'] button").count() == len([n for n in lin if not n["id"].startswith("zz-")]), f"{width}: tree nodes = lineage ({len(lin)})")
        check(page.locator(".diff .dl.add").count() > 0 and page.locator(".diff .dl.del").count() >= 0, f"{width}: diff add rows rendered")
        check(not hscroll(page)[0], f"{width}: versions no hscroll"); shot(page, f"fi-versions-{width}", full=True)
        page.locator("[aria-label='Version lineage tree'] button", has_text="bb-v1.2").first.click()
        page.wait_for_timeout(800)
        check("Prompt diff" in page.locator("main").inner_text(), f"{width}: pick works")
        # ---- star + note on overview
        page.goto(f"{BASE}/#/overview"); page.wait_for_selector("text=Recent runs")
        star = page.get_by_role("button", name="Star this run").first
        star.click(); page.wait_for_selector("button[aria-pressed=true][aria-label^='Remove star']")
        page.wait_for_timeout(400)
        check(any(r.get("starred") for r in api("/runs")[1]["items"]), f"{width}: star persisted via PATCH")
        page.get_by_role("button", name="Add a note to this run").first.click()
        page.get_by_label("Run note").fill(note); page.get_by_role("button", name="Save note").click(); page.wait_for_timeout(600)
        check(any(r.get("note") == note for r in api("/runs")[1]["items"]), f"{width}: note persisted")
        page.get_by_role("button", name="Starred (1)").click()
        check(page.locator("li:has-text('" + note + "')").count() == 1, f"{width}: starred filter shows only it")
        check(not hscroll(page)[0], f"{width}: overview no hscroll"); shot(page, f"fi-overview-{width}", full=True)
        page.reload(); page.wait_for_selector("text=Recent runs"); page.wait_for_selector(f"text={note}")
        # compare via row buttons
        
        page.locator("button[aria-label^='Compare run']").first.click()
        page.get_by_role("button", name="Compare with this").first.click(); page.wait_for_selector("text=Per persona")
        check("/compare?a=" in page.url, f"{width}: compare from overview row")
        # result page
        page.goto(f"{BASE}/#/result?run={A}"); page.wait_for_selector("text=Round result and release"); page.wait_for_timeout(800)
        page.get_by_label("Compare this run with").first.select_option(index=1); page.wait_for_selector("text=Per persona")
        check("/compare?a=" in page.url, f"{width}: compare from result page")
        # cleanup: unstar, clear note
        for r in api("/runs")[1]["items"]:
            if r.get("starred") or r.get("note") == note: api(f"/runs/{r['id']}", "PATCH", {"starred": False, "note": None})
        check(not w.console, f"{width}: no console errors/warnings {w.console}")
        check(not w.net, f"{width}: no http>=400 {w.net}")
        ctx.close()
    b.close()
print("FAILS:", fails); sys.exit(1 if fails else 0)
