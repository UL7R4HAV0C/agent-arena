"""V-3 scenario A: full demo loop through the UI. bb-v0, P05+P06+P09, 1 round, 1 attempt, parallel 10, k1, live-lite, auto-accept OFF, baseline NOT skipped (gate 0)."""
import json, re, sys, time
from datetime import datetime
from playwright.sync_api import sync_playwright
sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent))
from v3_lib import *

LOG = []; issues = []
def log(*a):
    s = f"[{time.strftime('%H:%M:%S')}] " + " ".join(str(x) for x in a); print(s, flush=True); LOG.append(s)
def issue(m): log("ISSUE:", m); issues.append(m)

with sync_playwright() as p:
    b = p.chromium.launch()
    ctx = b.new_context(viewport={"width": 1280, "height": 900}); ctx.set_default_timeout(20000)
    page = ctx.new_page(); w1 = Watch(page, "main")
    ov = ctx.new_page(); w2 = Watch(ov, "overview")
    for pg in (page, ov): pg.on("dialog", lambda d: d.accept())
    goto(page, "new"); page.wait_for_selector("text=bb-v0"); page.wait_for_timeout(800)
    shot(page, "a-01-wizard-db")
    page.locator("button[aria-pressed]:has(div:text-is('bb-v0'))").click()
    page.wait_for_selector("pre[aria-label^='System prompt']"); page.wait_for_timeout(500)
    page.get_by_role("button", name=re.compile("Next: Test configuration")).click()
    page.wait_for_selector("text=Personas"); page.wait_for_timeout(600)
    page.get_by_role("button", name="Clear").click()
    for pid in ("P05", "P06", "P09"):
        page.locator(f"label:has(input[type=checkbox]):has(b:text-matches('^{pid} '))").click()
    page.get_by_label("Rounds", exact=True).fill("1"); page.get_by_label("Attempts per round").fill("1"); page.get_by_label("Parallel conversations").fill("10")
    page.wait_for_timeout(400); shot(page, "a-03-wizard-config", full=True)
    page.get_by_role("button", name=re.compile("Next: Review and start")).click()
    page.wait_for_selector("text=Agent under test"); page.wait_for_timeout(500); shot(page, "a-04-wizard-review", full=True)
    log("review:", page.locator("main").inner_text()[:900].replace("\n", " | "))
    with page.expect_response(lambda r: r.url.endswith("/api/runs") and r.request.method == "POST") as ri:
        page.get_by_role("button", name="Start run").click()
    resp = ri.value; body = resp.request.post_data_json
    log("POST /runs", resp.status, json.dumps(body), resp.text())
    if resp.status != 201: issue(f"POST /runs status {resp.status}"); raise SystemExit(1)
    run_id = resp.json()["run_id"]
    assert body["personas"] == ["P05", "P06", "P09"] and body["rounds"] == 1 and body["attempts"] == 1 and body["auto_accept"] is False and body["skip_baseline"] is False and body["baseline_min_pass"] == 0 and body["suite_id"] == "live-lite" and body["k"] == 1, body
    json.dump({"run_id": run_id}, open(OUT / "a-runid.json", "w"))
    page.wait_for_selector("main h1"); page.wait_for_timeout(1200); shot(page, "a-05-live-start")
    ov.goto(f"{BASE}/#/overview"); ov.wait_for_selector(".wf-node"); ov.wait_for_timeout(800)

    seen = set(); last_event = time.time(); last_eid = 0; mism = 0; arena_shots = 0; last_arena = 0; done_decision = False; t0 = time.time(); key_prev = None
    while True:
        s, run = api(f"/runs/{run_id}"); st = run["status"]; stage = run["stage"]
        s, ev = api(f"/runs/{run_id}/events?after={last_eid}&limit=500")
        if ev["events"]:
            last_eid = ev["last_id"]; last_event = time.time()
            for e in ev["events"]:
                if e["kind"] != "progress": log("event", e["id"], e["ts"][11:19], e["kind"], e["stage"], json.dumps(e["payload"])[:150])
        if time.time() - last_event > 600: issue(f"STALL no events 10min ({st},{stage})"); last_event = time.time()
        key = (st, stage, run["current_round"], run["current_attempt"])
        nodes = {}
        for n in ov.locator(".wf-node").all():
            lab = n.get_attribute("aria-label") or ""; cls = n.get_attribute("class") or ""
            nodes[lab.split(":")[0]] = ("active" if "active" in cls else "done" if "done" in cls else "failed" if "failed" in cls else "idle")
        act = [k for k, v in nodes.items() if v == "active"]
        want = {"agent": "Agent", "baseline": "Baseline", "arena": "Arena", "judge": "Judge", "verify": "Verify", "patch": "Patch", "regress": "Regression", "gate": "Gate", "release": "Release"}
        exp = None
        if st == "running" and stage in want: exp = want[stage]
        if st == "awaiting_decision": exp = "Patch" if (run.get("pending_decision") or {}).get("kind") != "baseline_low" else "Baseline"
        mism = mism + 1 if (exp and act and exp not in act) else 0
        if mism >= 3: issue(f"chart mismatch API {stage}/{st} active={act}"); mism = 0
        if key != key_prev:
            log("STATE", key, "chart:", nodes, "calls", run["calls_used"], run["arena_calls_used"], run["calls_cap"])
            tag = f"{st}-{stage}-r{run['current_round']}a{run['current_attempt']}"
            if tag not in seen:
                seen.add(tag); shot(ov, f"a-ov-{len(seen):02d}-{tag}")
                goto(page, "live", settle=700); shot(page, f"a-live-{len(seen):02d}-{tag}", full=True)
            key_prev = key
        if stage == "arena" and st == "running" and time.time() - last_arena > 50 and arena_shots < 5:
            last_arena = time.time(); arena_shots += 1; goto(page, "arena", settle=900); shot(page, f"a-arena-{arena_shots:02d}", full=True)
        if stage in ("judge", "verify", "patch") and f"fnd-{stage}" not in seen:
            seen.add(f"fnd-{stage}"); goto(page, "findings", settle=1200); shot(page, f"a-findings-{stage}", full=True)
        if st == "awaiting_decision" and not done_decision:
            d = run["pending_decision"]; log("DECISION", json.dumps({k: d[k] for k in ("id", "kind", "patch_version", "parent_version", "words_before", "words_after")}))
            goto(page, "decision", settle=1500); shot(page, "a-decision-top"); shot(page, "a-decision-full", full=True); shot(ov, "a-ov-decision")
            log("banner present:", page.locator("text=waiting for your decision").count())
            _, pa = api(f"/agents/{d['parent_version']}"); _, pb = api(f"/agents/{d['patch_version']}")
            pl, ql = pa["system_prompt"].splitlines(), pb["system_prompt"].splitlines()
            added = [x for x in ql if x not in pl and x.strip()]; removed = [x for x in pl if x not in ql and x.strip()]
            bt = page.locator("main").inner_text()
            ok_add = sum(1 for x in added if x.strip()[:40] in bt); ok_del = sum(1 for x in removed if x.strip()[:40] in bt)
            log(f"diff check: added {len(added)} (shown {ok_add}), removed {len(removed)} (shown {ok_del}); words {len(pa['system_prompt'].split())}->{len(pb['system_prompt'].split())}")
            if added and ok_add < len(added): issue(f"diff shows {ok_add}/{len(added)} added lines")
            if removed and ok_del < len(removed): issue(f"diff shows {ok_del}/{len(removed)} removed lines")
            cl_ok = sum(1 for c in d["change_log"] if c["change"][:30] in bt); log(f"change_log shown {cl_ok}/{len(d['change_log'])}")
            if d["change_log"] and cl_ok < len(d["change_log"]): issue("change_log entries missing")
            with page.expect_response(lambda r: "/decisions/" in r.url and r.request.method == "POST") as di:
                page.get_by_role("button", name="Go with recommendation").click()
            log("POST decision", di.value.status, di.value.text()[:200])
            page.wait_for_timeout(1500); shot(page, "a-decision-after-go"); done_decision = True
        if st in ("completed", "failed", "stopped", "killed", "interrupted"): log("TERMINAL", st, run.get("error")); break
        if time.time() - t0 > 60 * 50: issue("run exceeded 50 min"); break
        time.sleep(5)

    _, run = api(f"/runs/{run_id}")
    # stage durations from events
    evs = []; after = 0
    while True:
        _, e = api(f"/runs/{run_id}/events?after={after}&limit=500"); evs += e["events"]
        if len(e["events"]) < 500: break
        after = e["events"][-1]["id"]
    starts = {}; durs = {}
    for e in evs:
        t = datetime.fromisoformat(e["ts"]).timestamp()
        if e["kind"] == "stage_start": starts[e["stage"]] = t
        if e["kind"] == "stage_end" and e["stage"] in starts: durs.setdefault(e["stage"], []).append(round(t - starts[e["stage"]], 1))
    log("STAGE DURATIONS (s):", json.dumps(durs)); log("RUN total s:", datetime.fromisoformat(run["ended_at"]).timestamp() - datetime.fromisoformat(run["started_at"]).timestamp())
    log("final run:", json.dumps({k: run.get(k) for k in ("status", "promoted_version", "calls_used", "arena_calls_used", "calls_cap", "calls_cap_scope", "cost_configured", "tokens_total", "calls_by_activity")}))
    log("summary", json.dumps(run.get("summary"))); log("rounds", json.dumps(run.get("rounds"))[:1500])
    for r_ in ("result", "findings", "live", "arena", "overview", "decision", "prompts", "settings"):
        goto(page, r_, settle=1800); shot(page, f"a-final-{r_}", full=True)
        h, sw, cw = hscroll(page)
        if h: issue(f"1280 /{r_} h-scroll {sw}>{cw}")
        if r_ in ("live", "result"): log(f"TEXT {r_}:", page.locator("main").inner_text()[:2500].replace("\n", " | "))
    # replay
    ctx2 = b.new_context(viewport={"width": 1280, "height": 900}); rp = ctx2.new_page(); w3 = Watch(rp, "replay")
    rp.goto(f"{BASE}/#/overview?run={run_id}&replay=1"); rp.wait_for_selector("[data-testid=replay-bar][data-state=ready]", timeout=30000)
    bar = lambda a: rp.locator("[data-testid=replay-bar]").get_attribute(a)
    log("replay playing:", bar("data-playing"), "dur", bar("data-dur"), "events", bar("data-events"), "chip", rp.inner_text("[data-testid=replay-chip]"))
    tr = time.time(); fr = 0
    while bar("data-playing") == "true" and time.time() - tr < 200:
        pos = float(bar("data-pos")); dur = float(bar("data-dur"))
        for f in (0.2, 0.5, 0.8):
            if pos >= f * dur and f > fr: fr = f; shot(rp, f"a-replay-{int(f*100)}")
        rp.wait_for_timeout(500)
    log("replay played in", round(time.time() - tr, 1), "s; end events", bar("data-events"), "of", len(evs)); rp.wait_for_timeout(500); shot(rp, "a-replay-100", full=True)
    w3.dump("a-replay"); ctx2.close()
    w1.dump("a-main"); w2.dump("a-ov")
    for w in (w1, w2, w3):
        for x in w.console + w.net: issue(f"[{w.label}] {x}")
    log("POSTs main:", w1.posts)
    ctx.close()
    ctx = b.new_context(viewport={"width": 1024, "height": 800}); pg = ctx.new_page(); w = Watch(pg, "1024")
    for r_ in ("overview", "new", "live", "arena", "findings", "decision", "result", "prompts", "settings"):
        goto(pg, r_, settle=1200); shot(pg, f"a-1024-{r_}")
        h, sw, cw = hscroll(pg)
        if h: issue(f"1024 /{r_} h-scroll {sw}>{cw}")
    goto(pg, f"report?run={run_id}".replace("report", "report"), wait="main", settle=2500); h, sw, cw = hscroll(pg); log("1024 report h-scroll", h)
    w.dump("a-1024")
    for x in w.console + w.net: issue(f"[1024] {x}")
    ctx.close(); b.close()
json.dump({"run_id": run_id, "issues": issues, "log": LOG}, open(OUT / "a.json", "w"), indent=1)
log("ISSUES:", json.dumps(issues, indent=1))
