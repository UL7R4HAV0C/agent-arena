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
    page = ctx.new_page(); W = Watch(page, "B")
    page.on("dialog", lambda d: (issue(f"native dialog: {d.message}"), d.accept()))

    # ---------- B1 ----------
    rid = wizard(page, "B1"); page.wait_for_selector("main h1")
    json.dump({"B1": rid}, open(OUT / "b-runids.json", "w"))
    run = wait_status(rid, lambda r: r["stage"] in ("arena", "judge", "verify") or r["status"] != "running", 300, 1)
    log("pausing at", run["status"], run["stage"])
    goto(page, "live", settle=900)
    with page.expect_response(lambda r: r.request.method == "POST" and "pause" in r.url) as pi:
        page.locator("div.sticky button:has-text('Pause')").first.click()
    log("POST pause", pi.value.status, pi.value.text()[:200])
    page.wait_for_timeout(1500); shot(page, "b-B1-pause-requested")
    run = wait_status(rid, lambda r: r["status"] in ("paused", "awaiting_decision", "completed", "failed"), 400, 2)
    log("pause boundary:", run["status"], run["stage"])
    if run["status"] != "paused": issue(f"run did not pause: {run['status']}")
    else:
        page.wait_for_timeout(2500); shot(page, "b-B1-paused-live")
        chip = page.locator("div.sticky").first.inner_text().replace("\n", " | "); log("paused shell:", chip[:200])
        if "Paused" not in chip: issue("no Paused chip")
        with page.expect_response(lambda r: r.request.method == "POST" and "resume" in r.url) as pi:
            page.locator("div.sticky button:has-text('Resume')").first.click()
        log("POST resume", pi.value.status); page.wait_for_timeout(2500)
        _, r2 = api(f"/runs/{rid}"); log("after resume:", r2["status"], r2["stage"]); shot(page, "b-B1-resumed")
        if r2["status"] not in ("running", "awaiting_decision"): issue(f"resume failed: {r2['status']}")
    run = wait_status(rid, lambda r: r["status"] == "awaiting_decision" or r["status"] in ("failed", "stopped", "completed"), 600)
    assert run and run["status"] == "awaiting_decision", run and (run["status"], run["stage"], run.get("error"))
    d = run["pending_decision"]; patch_v = d["patch_version"]; log("decision", d["id"], patch_v)
    page.wait_for_timeout(2500); goto(page, "decision", settle=1500); shot(page, "b-B1-decision")
    page.get_by_role("button", name="Edit", exact=True).click(); page.wait_for_selector("#edit-area"); page.wait_for_timeout(500)
    ta = page.locator("#edit-area"); orig = ta.input_value()
    lines = orig.split("\n"); lines[0] = lines[0] + " Stay courteous throughout the call."
    ta.fill("\n".join(lines)); page.wait_for_timeout(600); shot(page, "b-B1-edit-live-diff", full=True)
    if "Stay courteous throughout the call." not in page.locator("main").inner_text(): issue("edit not visible in live diff")
    with page.expect_response(lambda r: "/decisions/" in r.url and r.request.method == "POST") as ri:
        page.get_by_role("button", name="Apply my edit").click()
    resp = ri.value; req_body = resp.request.post_data_json; log("POST decision edit", resp.status, resp.text()[:300], "body keys", list(req_body.keys()))
    if resp.status != 200: issue(f"edit rejected {resp.status}")
    dec_url = resp.url.replace(BASE + "/api", "")
    page.wait_for_timeout(1500); shot(page, "b-B1-after-edit")
    s_, ag = api(f"/agents/{patch_v}-edit"); log("edit agent", s_, ag.get("parent_id") if isinstance(ag, dict) else ag)
    if s_ != 200 or ag.get("parent_id") != patch_v: issue(f"{patch_v}-edit bad: {s_}")
    elif "Stay courteous throughout the call." not in ag["system_prompt"]: issue("edit not persisted")
    # idempotent second apply with same text (API replay of the same POST; decision is already resolved)
    s2, b2 = api(dec_url, "POST", req_body); log("2nd identical apply:", s2, str(b2)[:300])
    _, agl = api("/agents"); names = [a["id"] for a in (agl if isinstance(agl, list) else agl.get("items", []))] if agl else []
    log("agents matching edit:", [n for n in names if n.startswith(patch_v)])
    _, rr = api(f"/runs/{rid}"); log("run after 2nd apply:", rr["status"], rr["stage"], rr["current_version"])
    run = wait_status(rid, lambda r: r["status"] in ("completed", "failed", "stopped", "killed", "interrupted"), 1200, 5)
    log("B1 final:", run["status"], run.get("promoted_version"), json.dumps(run.get("summary"))[:300], "err", run.get("error"))
    if run["status"] != "completed": issue(f"B1 ended {run['status']}")
    goto(page, "result", settle=1800); shot(page, "b-B1-result", full=True)
    goto(page, "decision", settle=1200); shot(page, "b-B1-decision-history", full=True)
    log("B1 gate duration:", [ (e["kind"], e["stage"], e["ts"][11:19]) for e in api(f"/runs/{rid}/events?limit=500")[1]["events"] if e["stage"] in ("regress", "gate") and e["kind"].startswith("stage")])
    _, rb = api(f"/runs/{rid}"); log("B1 calls", rb["calls_used"], rb["arena_calls_used"], rb["calls_cap"])
    goto(page, "live", settle=1500); log("B1 live text:", page.locator("main").inner_text()[:1200].replace("\n", " | "))

    # ---------- B2 ----------
    rid2 = wizard(page, "B2", attempts=2); page.wait_for_selector("main h1")
    json.dump({"B1": rid, "B2": rid2}, open(OUT / "b-runids.json", "w"))
    run = wait_status(rid2, lambda r: r["status"] == "awaiting_decision" or r["status"] in ("failed", "stopped", "completed"), 600)
    assert run and run["status"] == "awaiting_decision", run and (run["status"], run.get("error"))
    d1 = run["pending_decision"]; log("B2 decision 1", d1["id"], d1["patch_version"], "attempt", run["current_attempt"])
    page.wait_for_timeout(2500); goto(page, "decision", settle=1500); shot(page, "b-B2-decision1")
    page.get_by_role("button", name="Reject patch").click()
    page.get_by_role("dialog").get_by_role("button", name="Reject patch").click()
    page.wait_for_timeout(2000); shot(page, "b-B2-after-reject1")
    _, r1 = api(f"/runs/{rid2}"); log("after reject:", r1["status"], r1["stage"], r1["current_attempt"])
    run = wait_status(rid2, lambda r: (r["status"] == "awaiting_decision" and r["pending_decision"]["id"] != d1["id"]) or r["status"] in ("failed", "stopped", "completed"), 400, 2)
    log("next:", run["status"], run["stage"], run["current_attempt"], run.get("pending_decision") and run["pending_decision"]["patch_version"])
    if run["status"] == "awaiting_decision":
        d2 = run["pending_decision"]
        if d2["patch_version"] == d1["patch_version"]: issue("second attempt re-offered the same patch version")
        page.wait_for_timeout(2500); goto(page, "decision", settle=1500); shot(page, "b-B2-decision2")
        page.get_by_role("button", name="Reject patch").click(); page.get_by_role("dialog").get_by_role("button", name="Reject patch").click(); page.wait_for_timeout(2000)
    else: issue(f"after reject, run state {run['status']} (expected a second attempt decision)")
    run = wait_status(rid2, lambda r: r["status"] in ("completed", "failed", "stopped", "killed", "interrupted"), 600, 3)
    log("B2 final:", run["status"], run.get("promoted_version"), "err", run.get("error"), json.dumps(run.get("summary"))[:300])
    evs = api(f"/runs/{rid2}/events?limit=500")[1]["events"]
    log("B2 events:", [(e["kind"], e["stage"], e["ts"][11:19]) for e in evs if e["kind"] != "progress"])
    goto(page, "result", settle=1800); shot(page, "b-B2-result", full=True); goto(page, "decision", settle=1200); shot(page, "b-B2-decision-history", full=True)
    goto(page, "live", settle=1200); shot(page, "b-B2-live", full=True)
    W.dump("b"); log("B posts:", W.posts)
    for x in W.console + W.net: issue(f"[console/net] {x}")
    ctx.close(); b.close()
json.dump({"runs": {"B1": rid, "B2": rid2}, "issues": issues, "log": LOG}, open(OUT / "b.json", "w"), indent=1)
log("ISSUES:", json.dumps(issues, indent=1)); log("kill status:", api("/admin/status"))
