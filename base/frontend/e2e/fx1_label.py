"""F-X1: Label page. GETs hit the real API except /labels/queue and /labels/progress, which are fed from a REAL conversation
(the real labels tables are empty, nothing is assigned). Every POST is mocked, so no real label/assignment/calibration is written.
Usage: python fx1_label.py [base_url]   (python: /home/pv76/.pyenv/versions/3.11.9/bin/python)"""
import sys, json, pathlib, urllib.request
from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5173"
OUT = pathlib.Path("/tmp/arena/fx1"); OUT.mkdir(parents=True, exist_ok=True)
API = "http://127.0.0.1:8000"
fails = []
def check(c, m):
    if not c: fails.append(m); print("FAIL", m)
def g(p): return json.load(urllib.request.urlopen(API + p))
convs = g("/conversations?kind=labelled&limit=5")["items"]
cid = convs[0]["id"]
detail = g(f"/conversations/{cid}")
turns = [{"index": t["index"], "role": t["role"], "text": t["text"]} for t in detail["conversation"]["turns"]]
item = {"conversation_id": cid, "language": convs[0]["segment"]["language"], "turns": turns}
posted = {}
def j(route, status, body): route.fulfill(status=status, content_type="application/json", body=json.dumps(body))

with sync_playwright() as p:
    b = p.chromium.launch()
    for w in (1280, 1024):
        ctx = b.new_context(viewport={"width": w, "height": 900}); page = ctx.new_page()
        errs = []
        page.on("console", lambda m: errs.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
        page.on("pageerror", lambda e: errs.append(str(e)))
        state = {"mode": "empty", "labelled": 0}
        def queue(route):
            if state["mode"] == "empty": return j(route, 200, {"remaining": 0, "next": None})
            return j(route, 200, {"remaining": 5 - state["labelled"], "next": item})
        def progress(route):
            if state["mode"] == "empty": return j(route, 200, {})
            return j(route, 200, {"Pranshu": {"done": state["labelled"], "total": 5}})
        def labels(route):
            if route.request.method == "POST":
                posted["label"] = route.request.post_data_json; state["labelled"] += 1; return j(route, 200, {"ok": True})
            return route.fallback()
        page.route("**/api/labels/queue*", queue); page.route("**/api/labels/progress", progress)
        page.route("**/api/labels", labels)
        page.route("**/api/labels/assign", lambda r: (posted.__setitem__("assign", r.request.post_data_json), j(r, 200, {"n_shared": 2, "by_labeller": {"Pranshu": 5}}))[1])
        page.route("**/api/labels/splits", lambda r: j(r, 200, {"tune": 3, "calibrate": 1, "holdout": 1}))
        page.route("**/api/calibration/run", lambda r: (posted.__setitem__("cal", True), j(r, 200, {}))[1])
        page.goto(f"{BASE}/#/label"); page.wait_for_selector("text=Label and calibrate")
        page.wait_for_selector("text=Enter your name"); 
        page.screenshot(path=str(OUT / f"{w}_1_noname.png"), full_page=True)
        # enter name, empty queue
        page.fill("#labeller", "Pranshu"); page.click("text=Start labelling")
        page.wait_for_selector("text=Nothing is assigned to you")
        check("not enough labels" in page.inner_text("body").lower() or "Not enough labels" in page.inner_text("body"), "calibration blocked state")
        page.screenshot(path=str(OUT / f"{w}_2_empty.png"), full_page=True)
        # seed (mocked)
        page.fill("input[type=number]", "2"); page.click("text=Assign 2 shared")
        page.get_by_role("dialog").get_by_role("button", name="Assign", exact=True).click(); page.wait_for_timeout(400)
        check(posted.get("assign") == {"labellers": ["Pranshu"], "n_shared": 2, "force": False}, f"assign payload {posted.get('assign')}")
        # labelling mode
        state["mode"] = "queue"; page.reload(); page.wait_for_selector("text=Your label")
        page.wait_for_selector("text=Transcript"); page.wait_for_selector("text=Escalate disputes")
        body = page.inner_text("body")
        check("Judge verdict" not in body, "judge verdict hidden before submit")
        check(all(f"R{i}" in body for i in (1, 18)), "R1..R18 rendered")
        page.screenshot(path=str(OUT / f"{w}_3_form.png"), full_page=True)
        # keyboard: 1 on R1, 2 on R2.. then A, quality, enter
        page.locator("body").click(position={"x": 5, "y": 5})
        page.keyboard.press("1"); page.keyboard.press("2"); page.keyboard.press("3")
        page.keyboard.press("A"); page.keyboard.press("Shift+4")
        check(page.locator("[role=radio][aria-checked=true]").count() >= 19, "keyboard set states")
        page.screenshot(path=str(OUT / f"{w}_4_filled.png"), full_page=True)
        page.keyboard.press("Enter"); page.wait_for_selector("text=Judge verdict (revealed)")
        lb = posted["label"]
        check(lb["conversation_id"] == cid and lb["labeller"] == "Pranshu" and lb["quality"] == 4 and lb["failure_tags"] == ["R1"] and set(lb) == {"conversation_id", "labeller", "quality", "failure_tags"}, f"label payload {lb}")
        page.wait_for_timeout(600)
        page.screenshot(path=str(OUT / f"{w}_5_revealed.png"), full_page=True)
        page.keyboard.press("J"); page.wait_for_timeout(300)
        check(page.locator("text=Judge verdict (revealed)").count() == 0, "J returns to live item")
        # calibration confirm modal (never confirmed)
        page.click("text=Run calibration"); page.wait_for_selector("text=This spends LLM calls")
        check("one-shot" in page.inner_text("div[role=dialog]"), "modal explains one-shot")
        page.screenshot(path=str(OUT / f"{w}_6_modal.png"))
        page.click("div[role=dialog] >> text=Cancel"); check("cal" not in posted, "calibration not run")
        sw, cw = page.evaluate("[document.documentElement.scrollWidth, document.documentElement.clientWidth]")
        check(sw <= cw + 1, f"hscroll {w}: {sw}>{cw}")
        # settings link
        page.goto(f"{BASE}/#/settings"); page.wait_for_selector("text=Label page"); page.click("text=Label page"); page.wait_for_selector("text=Label and calibrate")
        check(not errs, f"console errors {w}: {errs}")
        ctx.close()
    b.close()
print("FAILS:", fails or "none")
sys.exit(1 if fails else 0)
