"""V-1 scenario S2 (real runs, sequential): (A) P09 skip-baseline run -> patch decision 'Edit' (live diff, Apply my edit, <patch>-edit created, run continues)
-> Pause then Resume during the gate; (B) tiny P09 run stopped mid-arena; (C) kill switch armed from Settings, Start blocked (503), DISARMED (verified with curl).
Usage: python v1_s2.py"""
import json, re, sys, time
from playwright.sync_api import sync_playwright
sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent))
from v1_lib import *

issues = []; LOG = []
def log(*a):
    s = f"[{time.strftime('%H:%M:%S')}] " + " ".join(str(x) for x in a); print(s, flush=True); LOG.append(s)
def issue(m): log("ISSUE:", m); issues.append(m)

def wizard(page, tag, skip_baseline=True):
    goto(page, "new"); page.wait_for_selector("text=bb-v0")
    page.locator("button[aria-pressed]:has(div:text-is('bb-v0'))").click()
    page.wait_for_selector("pre[aria-label^='System prompt']")
    page.get_by_role("button", name=re.compile("Next: Test configuration")).click()
    page.wait_for_selector("text=Personas"); page.get_by_role("button", name="Clear").click()
    page.locator("label:has(input[type=checkbox]):has(b:text-matches('^P09 '))").click()
    page.get_by_label("Rounds", exact=True).fill("1"); page.get_by_label("Attempts per round").fill("1")
    if skip_baseline: page.get_by_role("switch", name="Skip the baseline").click()
    page.get_by_role("button", name=re.compile("Next: Review and start")).click()
    page.wait_for_selector("text=Agent under test"); shot(page, f"s2-{tag}-review", full=True)
    with page.expect_response(lambda r: r.url.endswith("/api/runs") and r.request.method == "POST") as ri:
        page.get_by_role("button", name="Start run").click()
    r = ri.value; log(tag, "POST /runs", r.status, r.text())
    return r.json().get("run_id") if r.status == 201 else None

def wait_status(run_id, pred, timeout=900, every=2):
    t0 = time.time()
    while time.time() - t0 < timeout:
        _, run = api(f"/runs/{run_id}")
        if pred(run): return run
        time.sleep(every)
    return None

with sync_playwright() as p:
    b = p.chromium.launch(); ctx = b.new_context(viewport={"width": 1280, "height": 900}); ctx.set_default_timeout(20000)
    page = ctx.new_page(); W = Watch(page)
    page.on("dialog", lambda d: (issue(f"native dialog shown: {d.message}"), d.accept()))

    # ---------- A: edit + pause/resume ----------
    rid = wizard(page, "A"); assert rid, "no run id"
    run = wait_status(rid, lambda r: r["status"] == "awaiting_decision" or r["status"] in ("failed", "stopped", "completed"), 600)
    assert run and run["status"] == "awaiting_decision", run
    d = run["pending_decision"]; patch_v = d["patch_version"]; log("decision", d["id"], patch_v)
    page.wait_for_timeout(2500)
    goto(page, "decision", settle=1500); shot(page, "s2-A-decision")
    page.get_by_role("button", name="Edit", exact=True).click(); page.wait_for_selector("#edit-area"); page.wait_for_timeout(500)
    ta = page.locator("#edit-area"); orig = ta.input_value()
    stat_before = page.locator("text=/\\+\\d+ -\\d+ lines/").first.inner_text() if page.locator("text=/\\+\\d+ -\\d+ lines/").count() else ""
    lines = orig.split("\n"); lines[0] = lines[0] + " Stay courteous throughout the call."
    ta.fill("\n".join(lines)); page.wait_for_timeout(600)
    shot(page, "s2-A-edit-live-diff", full=True)
    body = page.locator("main").inner_text()
    if "Stay courteous throughout the call." not in body: issue("edited sentence not visible in live diff")
    log("diff stat before/after:", stat_before, "->", page.locator("text=/\\+\\d+ -\\d+ lines/").first.inner_text())
    with page.expect_response(lambda r: "/decisions/" in r.url and r.request.method == "POST") as ri:
        page.get_by_role("button", name="Apply my edit").click()
    resp = ri.value; log("POST decision edit", resp.status, resp.text()[:400])
    page.wait_for_timeout(1500); shot(page, "s2-A-after-edit")
    if resp.status != 200: issue(f"edit rejected: {resp.text()[:300]}")
    s_, ag = api(f"/agents/{patch_v}-edit"); log("agent", f"{patch_v}-edit", s_, (ag or {}).get("parent_id") if isinstance(ag, dict) else ag)
    if s_ != 200 or ag.get("parent_id") != patch_v: issue(f"{patch_v}-edit missing or wrong parent: {s_} {str(ag)[:200]}")
    elif "Stay courteous throughout the call." not in ag["system_prompt"]: issue("edited prompt not persisted")
    run = wait_status(rid, lambda r: r["status"] == "running" and r["stage"] in ("regress", "gate"), 60); log("after edit:", run and (run["status"], run["stage"], run["current_version"]))
    if not run: issue("run did not continue after edit")
    # pause during gate
    run = wait_status(rid, lambda r: r["stage"] == "gate" or r["status"] != "running", 300)
    log("pausing in", run["status"], run["stage"])
    goto(page, "live", settle=1000)
    page.locator("header + div button:has-text('Pause'), div.sticky button:has-text('Pause')").first.click()
    page.wait_for_timeout(1800); shot(page, "s2-A-pause-requested")
    _, r1 = api(f"/runs/{rid}"); log("after pause click:", r1["status"], r1["stage"])
    chip = page.locator("div.sticky span.font-mono").first.inner_text()
    run = wait_status(rid, lambda r: r["status"] in ("paused", "completed", "failed"), 600, 3)
    log("pause boundary:", run["status"], run["stage"])
    if run["status"] != "paused": issue(f"run did not pause at the stage boundary: {run['status']}")
    else:
        page.wait_for_timeout(2500); shot(page, "s2-A-paused-live"); goto(page, "overview", settle=900); shot(page, "s2-A-paused-overview")
        st_chip = page.locator("div.sticky").first.inner_text(); log("paused shell text:", st_chip.replace("\n", " | ")[:200])
        if "Paused" not in st_chip: issue("shell does not show a Paused chip")
        page.locator("div.sticky button:has-text('Resume')").first.click(); page.wait_for_timeout(2500)
        _, r2 = api(f"/runs/{rid}"); log("after resume:", r2["status"], r2["stage"]); shot(page, "s2-A-resumed")
        if r2["status"] not in ("running", "completed"): issue(f"resume did not resume: {r2['status']}")
    run = wait_status(rid, lambda r: r["status"] in ("completed", "failed", "stopped", "killed", "interrupted"), 900, 5)
    log("A final:", run["status"], run.get("promoted_version"), json.dumps(run.get("summary"))[:300])
    goto(page, "result", settle=1800); shot(page, "s2-A-result", full=True)
    goto(page, "decision", settle=1200); shot(page, "s2-A-decision-history", full=True)

    # ---------- B: stop mid-arena ----------
    rid2 = wizard(page, "B"); assert rid2
    page.wait_for_selector("main h1")
    run = wait_status(rid2, lambda r: r["stage"] in ("arena", "judge", "verify", "patch") or r["status"] != "running", 300, 1)
    log("B about to stop at:", run["status"], run["stage"])
    if run["stage"] != "arena": issue(f"B: could not catch the arena stage, stopping at {run['stage']}")
    page.locator("div.sticky button:has-text('Stop')").first.click()
    page.get_by_role("dialog").get_by_role("button", name="Stop run").click()
    page.wait_for_timeout(2500); shot(page, "s2-B-stopped-live")
    run = wait_status(rid2, lambda r: r["status"] in ("stopped", "completed", "failed", "killed"), 120, 2)
    log("B final:", run["status"], run["stage"])
    if run["status"] != "stopped": issue(f"B: expected stopped, got {run['status']}")
    page.wait_for_timeout(3000)
    shell = page.locator("div.sticky").first.inner_text().replace("\n", " | "); log("B shell:", shell[:200])
    if "Stopped" not in shell: issue("B: shell chip does not say Stopped")
    nodes = [(n.get_attribute("aria-label")) for n in page.locator(".wf-node").all()]; log("B chart:", nodes)
    for r_ in ("overview", "arena", "findings", "result", "decision"):
        goto(page, r_, settle=1500); shot(page, f"s2-B-{r_}")

    # ---------- C: kill switch ----------
    goto(page, "settings", settle=1500)
    page.get_by_role("switch", name="Arm the kill switch").click()
    page.get_by_role("dialog").get_by_role("button", name="Arm kill switch").click()
    page.wait_for_timeout(2500); shot(page, "s2-C-armed-settings", full=True)
    _, st = api("/admin/status"); log("admin/status armed:", st)
    if not st["killed"]: issue("kill switch did not arm")
    banner = page.locator("text=Kill switch engaged").count(); log("banner count:", banner)
    if not banner: issue("kill banner not shown")
    code, body = api("/runs", "POST", {"start_version": "bb-v0", "personas": ["P09"], "rounds": 1, "attempts": 1, "skip_baseline": True}); log("POST /runs while killed:", code, body)
    if code != 503: issue(f"Start while killed returned {code}, expected 503")
    goto(page, "new", settle=800); page.locator("button[aria-pressed]:has(div:text-is('bb-v0'))").click()
    page.get_by_role("button", name=re.compile("Next: Test configuration")).click(); page.get_by_role("button", name=re.compile("Next: Review and start")).click()
    page.wait_for_selector("text=Agent under test"); page.wait_for_timeout(800); shot(page, "s2-C-wizard-blocked", full=True)
    dis = page.get_by_role("button", name="Start run").is_disabled(); log("Start disabled while killed:", dis)
    if not dis: issue("Start button enabled while the kill switch is armed")
    # disarm via banner
    page.locator("button:has-text('Disarm and resume')").first.click(); page.wait_for_timeout(2500)
    _, st = api("/admin/status"); log("admin/status after disarm:", st)
    if st["killed"]:
        api("/admin/resume", "POST"); issue("banner Disarm did not disarm; disarmed via API")
    shot(page, "s2-C-disarmed")
    _, st = api("/admin/status"); assert st["killed"] is False, st
    for x in W.drain(): issue(f"[console/net] {x}")
    ctx.close(); b.close()
json.dump({"runs": {"A": rid, "B": rid2}, "issues": issues, "log": LOG}, open(OUT / "s2.json", "w"), indent=1)
log("ISSUES:", json.dumps(issues, indent=1)); log("FINAL kill status:", api("/admin/status"))
