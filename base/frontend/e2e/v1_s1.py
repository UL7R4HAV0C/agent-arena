"""V-1 scenario S1: REAL run through the UI only (bb-v0, personas P06+P09, 1 round, 1 attempt, parallel 10, k 1, live-lite,
auto-accept OFF, baseline gate 0, baseline NOT skipped). Spends real credits. Screenshots into v1/s1-*.png, findings into s1.json.
Usage: python v1_s1.py"""
import json, re, sys, time
from playwright.sync_api import sync_playwright
sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent))
from v1_lib import *

LOG = []
def log(*a):
    s = f"[{time.strftime('%H:%M:%S')}] " + " ".join(str(x) for x in a)
    print(s, flush=True); LOG.append(s)

issues = []
def issue(msg):
    log("ISSUE:", msg); issues.append(msg)

with sync_playwright() as p:
    b = p.chromium.launch()
    ctx = b.new_context(viewport={"width": 1280, "height": 900})
    ctx.set_default_timeout(20000)
    page = ctx.new_page(); w1 = Watch(page)
    ov = ctx.new_page(); w2 = Watch(ov)
    for pg in (page, ov): pg.on("dialog", lambda d: d.accept())

    # ---------- wizard ----------
    goto(page, "new")
    page.wait_for_selector("text=bb-v0"); page.wait_for_timeout(800)
    shot(page, "s1-01-wizard-db")
    page.locator("button[aria-pressed]:has(div:text-is('bb-v0'))").click()
    page.wait_for_selector("pre[aria-label^='System prompt']"); page.wait_for_timeout(500)
    shot(page, "s1-02-wizard-selected", full=True)
    page.get_by_role("button", name=re.compile("Next: Test configuration")).click()
    page.wait_for_selector("text=Personas"); page.wait_for_timeout(600)
    page.get_by_role("button", name="Clear").click()
    for pid in ("P06", "P09"):
        page.locator(f"label:has(input[type=checkbox]):has(b:text-matches('^{pid} '))").click()
    page.get_by_label("Rounds", exact=True).fill("1")
    page.get_by_label("Attempts per round").fill("1")
    page.get_by_label("Parallel conversations").fill("10")
    page.wait_for_timeout(400)
    shot(page, "s1-03-wizard-config", full=True)
    page.get_by_role("button", name=re.compile("Next: Review and start")).click()
    page.wait_for_selector("text=Agent under test"); page.wait_for_timeout(500)
    shot(page, "s1-04-wizard-review", full=True)
    review = page.locator("main").inner_text()
    log("review text:", review[:900].replace("\n", " | "))
    with page.expect_response(lambda r: r.url.endswith("/api/runs") and r.request.method == "POST") as ri:
        page.get_by_role("button", name="Start run").click()
    resp = ri.value
    body = resp.request.post_data_json
    log("POST /runs", resp.status, json.dumps(body), resp.text())
    run_id = resp.json()["run_id"]
    assert body["personas"] == ["P06", "P09"] and body["rounds"] == 1 and body["attempts"] == 1 and body["auto_accept"] is False and body["skip_baseline"] is False and body["baseline_min_pass"] == 0 and body["suite_id"] == "live-lite" and body["k"] == 1, body
    page.wait_for_selector("main h1"); page.wait_for_timeout(1200)
    shot(page, "s1-05-live-start")
    ov.goto(f"{BASE}/#/overview"); ov.wait_for_selector(".wf-node"); ov.wait_for_timeout(800)
    json.dump({"run_id": run_id}, open(OUT / "s1-runid.json", "w"))

    # ---------- drive ----------
    seen = set(); last_event = time.time(); last_eid = 0; mism = 0
    arena_shots = 0; last_arena = 0; done_decision = False; t0 = time.time()
    key_prev = None
    while True:
        s, run = api(f"/runs/{run_id}")
        st = run["status"]; stage = run["stage"]
        s, ev = api(f"/runs/{run_id}/events?after={last_eid}&limit=500")
        if ev["events"]:
            last_eid = ev["last_id"]; last_event = time.time()
            for e in ev["events"]:
                if e["kind"] != "progress": log("event", e["id"], e["kind"], e["stage"], json.dumps(e["payload"])[:160])
        if time.time() - last_event > 600: issue(f"STALL: no events for 10 min (status {st}, stage {stage})"); last_event = time.time()
        key = (st, stage, run["current_round"], run["current_attempt"])
        # chart vs API
        nodes = {}
        for n in ov.locator(".wf-node").all():
            lab = n.get_attribute("aria-label") or ""; cls = n.get_attribute("class") or ""
            nodes[lab.split(":")[0]] = ("active" if "active" in cls else "done" if "done" in cls else "failed" if "failed" in cls else "idle")
        act = [k for k, v in nodes.items() if v == "active"]
        want = {"agent": "Agent", "baseline": "Baseline", "arena": "Arena", "judge": "Judge", "verify": "Verify", "patch": "Patch", "regress": "Regression", "gate": "Gate", "release": "Release"}
        exp = None
        if st == "running" and stage in want: exp = want[stage]
        if st == "awaiting_decision": exp = "Patch" if (run.get("pending_decision") or {}).get("kind") != "baseline_low" else "Baseline"
        if exp and act and exp not in act: mism += 1
        else: mism = 0
        if mism >= 3: issue(f"chart mismatch: API stage={stage}/{st} but active nodes={act} nodes={nodes}"); mism = 0
        if key != key_prev:
            log("STATE", key, "chart:", nodes)
            tag = f"{st}-{stage}-r{run['current_round']}a{run['current_attempt']}"
            if tag not in seen:
                seen.add(tag)
                shot(ov, f"s1-ov-{len(seen):02d}-{tag}")
                goto(page, "live", settle=700); shot(page, f"s1-live-{len(seen):02d}-{tag}", full=True)
            key_prev = key
        if stage == "arena" and st == "running" and time.time() - last_arena > 50 and arena_shots < 8:
            last_arena = time.time(); arena_shots += 1
            goto(page, "arena", settle=900); shot(page, f"s1-arena-{arena_shots:02d}", full=True)
            log("arena text sample:", page.locator("main").inner_text()[:300].replace("\n", " | "))
        if stage in ("judge", "verify", "patch") and f"fnd-{stage}" not in seen:
            seen.add(f"fnd-{stage}"); goto(page, "findings", settle=1200); shot(page, f"s1-findings-{stage}", full=True)
        if st == "awaiting_decision" and not done_decision:
            d = run["pending_decision"]; log("DECISION", json.dumps({k: d[k] for k in ("id", "kind", "patch_version", "parent_version", "words_before", "words_after")}))
            if d["kind"] == "baseline_low":
                issue("unexpected baseline_low decision with baseline gate 0")
            goto(page, "decision", settle=1500); shot(page, "s1-decision-top"); shot(page, "s1-decision-full", full=True)
            shot(ov, "s1-ov-decision")
            banner = page.locator("text=waiting for your decision").count()
            log("banner present:", banner)
            _, pa = api(f"/agents/{d['parent_version']}"); _, pb = api(f"/agents/{d['patch_version']}")
            pl, ql = pa["system_prompt"].splitlines(), pb["system_prompt"].splitlines()
            added = [x for x in ql if x not in pl and x.strip()]; removed = [x for x in pl if x not in ql and x.strip()]
            body_text = page.locator("main").inner_text()
            ok_add = sum(1 for x in added if x.strip()[:40] in body_text); ok_del = sum(1 for x in removed if x.strip()[:40] in body_text)
            log(f"diff check: added {len(added)} (shown {ok_add}), removed {len(removed)} (shown {ok_del})")
            if added and ok_add < max(1, len(added) // 2): issue(f"diff view shows only {ok_add}/{len(added)} added lines")
            cl_ok = sum(1 for c in d["change_log"] if c["change"][:30] in body_text)
            log(f"change_log shown {cl_ok}/{len(d['change_log'])}")
            if d["change_log"] and cl_ok < len(d["change_log"]): issue("change_log entries missing from page")
            page.get_by_role("button", name="Go with recommendation").click()
            page.wait_for_timeout(1500); shot(page, "s1-decision-after-go")
            _, r2 = api(f"/runs/{run_id}"); log("after go: status", r2["status"], r2["stage"])
            done_decision = True
        if st in ("completed", "failed", "stopped", "killed", "interrupted"):
            log("TERMINAL", st, run.get("error")); break
        if time.time() - t0 > 60 * 45: issue("run exceeded 45 min"); break
        time.sleep(5)

    # ---------- result ----------
    _, run = api(f"/runs/{run_id}")
    for r_ in ("result", "findings", "live", "arena", "overview", "decision", "prompts", "settings"):
        goto(page, r_, settle=1800); shot(page, f"s1-final-{r_}", full=True)
    goto(page, "result", settle=2000)
    txt = page.locator("main").inner_text()
    log("RESULT TEXT:", txt[:2500].replace("\n", " | "))
    so = page.get_by_role("button", name=re.compile("sign", re.I))
    log("signoff buttons:", so.count(), [(so.nth(i).inner_text(), so.nth(i).is_disabled()) for i in range(so.count())])
    _, rd = api(f"/readiness/{run['current_version']}"); log("readiness API:", json.dumps(rd))
    log("final run summary:", json.dumps(run.get("summary")), "rounds:", json.dumps(run.get("rounds"))[:900])
    for w, n in ((w1, "page"), (w2, "overview")):
        for x in w.drain(): issue(f"[{n}] {x}")
    ctx.close()
    # 1024 pass
    ctx = b.new_context(viewport={"width": 1024, "height": 800}); pg = ctx.new_page(); w = Watch(pg)
    for r_ in ("overview", "new", "live", "arena", "findings", "decision", "result", "prompts", "settings"):
        goto(pg, r_, settle=1500); shot(pg, f"s1-1024-{r_}")
        h, sw, cw = hscroll(pg)
        if h: issue(f"1024 /{r_} horizontal scroll {sw}>{cw}")
    for x in w.drain(): issue(f"[1024] {x}")
    ctx.close(); b.close()
json.dump({"run_id": run_id, "issues": issues, "log": LOG}, open(OUT / "s1.json", "w"), indent=1)
log("ISSUES:", json.dumps(issues, indent=1))
