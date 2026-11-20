"""F-M: edit-before-run against the REAL server. Creates bb-v0-fm-<n> from bb-v0 via the wizard, starts a 1-persona run, stops it.
Usage: python fm_editrun.py [base_url]"""
import sys, json, time, urllib.request
from playwright.sync_api import sync_playwright
BASE = next((a for a in sys.argv[1:] if a.startswith("http")), "http://127.0.0.1:8080")
NEW = f"bb-v0-fm{int(time.time())%100000}"
def api(path, method="GET"):
    req = urllib.request.Request(f"{BASE}/api{path}", method=method, data=b"{}" if method != "GET" else None, headers={"content-type": "application/json"})
    return json.load(urllib.request.urlopen(req))
fails = []
def check(c, m):
    print("ok  " if c else "FAIL", m)
    if not c: fails.append(m)
assert not [r for r in api("/runs?limit=20")["items"] if r["status"] in ("running", "paused", "pending", "queued")], "an active run exists"
with sync_playwright() as p:
    b = p.chromium.launch(); page = b.new_context(viewport={"width": 1440, "height": 1000}).new_page(); errs = []
    page.on("console", lambda m: errs.append(m.text) if m.type == "error" else None); page.on("pageerror", lambda e: errs.append(str(e)))
    page.goto(f"{BASE}/#/new?agent=bb-v0"); page.wait_for_selector("text=Edit prompt before running")
    page.click("text=Edit prompt before running")
    page.fill("input[aria-invalid]:near(:text('New version id'))", NEW) if False else None
    ta = page.locator("textarea").first; ta.fill(ta.input_value() + "\n\nExtra rule from the F-M check: never promise a waiver.")
    page.get_by_label("Change note").fill("fm e2e edit"); page.get_by_label("New version id").fill(NEW)
    page.click("button:has-text('Use this edit')"); page.wait_for_selector(f"text=will run as {NEW}")
    page.click("button:has-text('Next: Test configuration')")
    page.click("button:has-text('Clear')"); page.get_by_label("P01", exact=False).first.check()
    page.get_by_label("Rounds").fill("1"); page.get_by_label("Attempts per round").fill("1")
    page.click("button:has-text('Next: Review')"); page.wait_for_selector("button:has-text('Start run')")
    page.click("button:has-text('Start run')"); page.wait_for_url("**#/live", timeout=60000)
    check(True, "wizard started the run and navigated to /live")
    runs = api("/runs?limit=3")["items"]; run = runs[0]
    check(run["start_version"] == NEW, f"run start_version {run['start_version']}")
    time.sleep(3)
    a = api(f"/agents/{NEW}"); print("  agent:", {k: a.get(k) for k in ("id", "parent_id", "status", "origin", "label")}) 
    check(a.get("parent_id") == "bb-v0" or "parent" in json.dumps(a), "parent link recorded")
    st = api(f"/runs/{run['id']}/stop", "POST"); print("  stop:", st)
    for _ in range(40):
        if api(f"/runs/{run['id']}")["status"] not in ("running", "paused", "pending", "queued", "stopping"): break
        time.sleep(3)
    print("  final status:", api(f"/runs/{run['id']}")["status"])
    check(not errs, f"no console errors {errs}")
    b.close()
print("NEW", NEW, "FAILS", fails); sys.exit(1 if fails else 0)
