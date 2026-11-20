"""V-3 scenario B: tiny P09 runs. B1 pause/resume + Edit (+ idempotent re-apply). B2 Reject, attempts=2 (next-attempt behaviour, then reject again)."""
import json, re, sys, time
from playwright.sync_api import sync_playwright
sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent))
from v3_lib import *
issues = []; LOG = []
def log(*a):
    s = f"[{time.strftime('%H:%M:%S')}] " + " ".join(str(x) for x in a); print(s, flush=True); LOG.append(s)
def issue(m): log("ISSUE:", m); issues.append(m)

def wizard(page, tag, attempts=1):
    goto(page, "new"); page.wait_for_selector("text=bb-v0")
    page.locator("button[aria-pressed]:has(div:text-is('bb-v0'))").click()
    page.wait_for_selector("pre[aria-label^='System prompt']")
    page.get_by_role("button", name=re.compile("Next: Test configuration")).click()
    page.wait_for_selector("text=Personas"); page.get_by_role("button", name="Clear").click()
    page.locator("label:has(input[type=checkbox]):has(b:text-matches('^P09 '))").click()
    page.get_by_label("Rounds", exact=True).fill("1"); page.get_by_label("Attempts per round").fill(str(attempts))
    page.get_by_role("switch", name="Skip the baseline").click()
    page.get_by_role("button", name=re.compile("Next: Review and start")).click()
    page.wait_for_selector("text=Agent under test"); shot(page, f"b-{tag}-review", full=True)
    with page.expect_response(lambda r: r.url.endswith("/api/runs") and r.request.method == "POST") as ri:
        page.get_by_role("button", name="Start run").click()
    r = ri.value; log(tag, "POST /runs", r.status, json.dumps(r.request.post_data_json), r.text())
    assert r.status == 201, r.text()
    return r.json()["run_id"]

def wait_status(run_id, pred, timeout=900, every=2):
    t0 = time.time()
    while time.time() - t0 < timeout:
        _, run = api(f"/runs/{run_id}")
        if pred(run): return run
        time.sleep(every)
    return None

with sync_playwright() as p:
    b = p.chromium.launch(); ctx = b.new_context(viewport={"width": 1280, "height": 900}); ctx.set_default_timeout(20000)
    page = ctx.new_page(); W = Watch(page, "B3")
    rid2 = wizard(page, "B3", attempts=2); page.wait_for_selector("main h1")
    seen = set()
    for i in range(2):
        run = wait_status(rid2, lambda r: (r["status"] == "awaiting_decision" and r["pending_decision"]["id"] not in seen) or r["status"] in ("failed", "stopped", "completed"), 600)
        if run["status"] != "awaiting_decision": log("run ended", run["status"]); break
        d = run["pending_decision"]; seen.add(d["id"]); log("decision", d["id"], d["patch_version"], "attempt", d["attempt"])
        page.wait_for_timeout(2500); goto(page, "decision", settle=1500); shot(page, f"b3-decision{i+1}")
        if d["attempt"] >= 2: log("last attempt, rejecting"); 
        page.get_by_role("button", name="Reject patch").click(); page.get_by_role("dialog").get_by_role("button", name="Reject patch").click(); page.wait_for_timeout(2500); shot(page, f"b3-after-reject{i+1}")
        _, rr = api(f"/runs/{rid2}"); log("after reject:", rr["status"], rr["stage"], "attempt", rr["current_attempt"])
        if d["attempt"] >= 2: break
    run = wait_status(rid2, lambda r: r["status"] in ("completed", "failed", "stopped", "killed", "interrupted"), 400, 3)
    log("B3 final:", run["status"])
    log("events:", [(e["kind"], e["stage"], e["ts"][11:19]) for e in api(f"/runs/{rid2}/events?limit=500")[1]["events"] if e["kind"] != "progress"])
    goto(page, "decision", settle=1500); shot(page, "b3-history", full=True); goto(page, "live", settle=1500); shot(page, "b3-live", full=True)
    W.dump("b3"); log("posts", W.posts); log("console/net", W.console, W.net)
    b.close()
log("kill", api("/admin/status"))
