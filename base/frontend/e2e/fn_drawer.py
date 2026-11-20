"""F-N: transcript drawer with violating-turn highlight, judge votes and replay card (real run, GET only)."""
import pathlib, json, urllib.request, sys
from playwright.sync_api import sync_playwright
BASE = "http://127.0.0.1:8080"
OUT = pathlib.Path("/tmp/arena/fn")
rid = "56eb03b3-2889-4ca5-9aa1-3b868c78e58d"
rows = json.load(urllib.request.urlopen(f"{BASE}/api/rounds/865de6ee-8e38-4e7a-8bd0-06f2bb047672"))
cid = next(r["conversation_id"] for r in rows if r["outcome"] == "failed" and r["verified"])
with sync_playwright() as p:
    b = p.chromium.launch(); pg = b.new_page(viewport={"width": 1440, "height": 1000}); errs = []
    pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
    pg.goto(f"{BASE}/#/arena?run={rid}&tx={cid}"); pg.wait_for_timeout(5000)
    body = pg.inner_text("body")
    print("violated tag:", "violated" in body, "| replay card:", "Replay verification" in body, "| votes:", "Judge votes" in body, "| reproduced:", "Reproduced" in body, errs)
    pg.screenshot(path=str(OUT / "drawer.png")); b.close()
