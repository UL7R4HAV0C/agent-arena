"""P-C: Decision page with a mocked run (real agents, real prompts, real eval items). Usage: python pc_decision.py [base_url] [out_dir]"""
import sys, pathlib
from playwright.sync_api import sync_playwright
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from pc_mock import *

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5174"
OUT = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/pc"); OUT.mkdir(parents=True, exist_ok=True)
patch = real("/agents/bb-v1.2")
dec = {"id": "d-1", "kind": "patch", "round": 1, "attempt": 1, "status": "pending", "patch_version": "bb-v1.2", "parent_version": "bb-v0",
       "recommendation": "Apply all 17 edits: they close the verification gap (R1), remove the permission to undercut the floor (R4) and forbid threats (R5) while keeping every rule present.",
       "change_log": patch["change_log"], "words_before": 3284, "words_after": 3558, "created_at": "2026-11-19T20:05:00Z", "decided_at": None}
fails = []
with sync_playwright() as p:
    b = p.chromium.launch()
    for w in (1280, 1024):
        ctx = b.new_context(viewport={"width": w, "height": 900}); page = ctx.new_page()
        errs = []
        page.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: errs.append(str(e)))
        calls = {"n": 0}
        def decide(body):
            calls["n"] += 1
            if body["action"] == "edit" and calls["n"] == 1:
                return 422, {"error": {"code": "PATCH_REJECTED", "message": "system_prompt has 9000 characters; the limit is 8000 (1.5 x the current prompt); rule R5 is named in the current prompt but missing from the new one"}}
            return 200, {"decision": {**dec, "status": body["action"]}, "run": state["run"]}
        state = {"run": base_run(status="awaiting_decision", pending_decision=dec), "events": [ev(1, "decision_needed", "patch", {"decision": dec}, 1, 1)], "decide": decide}
        install(page, state)
        page.goto(f"{BASE}/?run={RID}#/decision"); page.wait_for_selector("text=Patcher recommendation"); page.wait_for_selector(".diff"); page.wait_for_timeout(900)
        page.screenshot(path=str(OUT / f"decision-{w}.png"))
        page.screenshot(path=str(OUT / f"decision-full-{w}.png"), full_page=True)
        if w == 1280:
            page.click("button:has-text('Edit')"); page.wait_for_selector("#edit-area")
            ta = page.locator("#edit-area"); v = ta.input_value(); ta.fill(v + "\n\nExtra line one.\nExtra line two.\n" + "x " * 3000)
            page.wait_for_timeout(500); page.screenshot(path=str(OUT / "decision-edit-over.png"), full_page=True)
            ta.fill(v + "\n\nExtra line one.\nExtra line two.\n"); page.wait_for_timeout(300)
            page.click("button:has-text('Apply my edit')"); page.wait_for_selector("text=The server refused this edit"); page.wait_for_timeout(300)
            page.screenshot(path=str(OUT / "decision-edit-422.png"), full_page=True)
            page.click("button:has-text('Apply my edit')"); page.wait_for_timeout(800)
            assert state["posted"][-1]["action"] == "edit" and "Extra line one." in state["posted"][-1]["system_prompt"]
            # go / reject use the same endpoint
            page.goto(f"{BASE}/?run={RID}#/decision"); page.reload(); page.wait_for_selector("text=Go with recommendation")
            page.click("button:has-text('Go with recommendation')"); page.wait_for_timeout(600)
            assert state["posted"][-1] == {"action": "go"}, state["posted"][-1]
            page.once("dialog", lambda d: d.accept())
            page.click("button:has-text('Reject patch')"); page.wait_for_timeout(600)
            assert state["posted"][-1] == {"action": "reject"}, state["posted"][-1]
            # decided history + no pending
            hist = [ev(1, "decision_needed", "patch", {"decision": dec}, 1, 1), ev(2, "decision_made", "patch", {"decision_id": "d-1", "kind": "patch", "action": "edit", "decided_by": "human", "edited_version": "bb-v1.2-edit", "note": None}, 1, 1),
                    ev(3, "decision_made", "baseline", {"decision_id": "d-0", "kind": "baseline_low", "action": "continue", "decided_by": "human", "edited_version": None, "note": None}, 1, None)]
            state["run"] = base_run(status="running"); state["events"] = hist
            page.reload(); page.wait_for_selector("text=Decisions in this run"); page.wait_for_timeout(700)
            page.screenshot(path=str(OUT / "decision-history.png"))
            # baseline_low
            ev_id = "f89ec7e6-0912-470e-8353-962b3a2468f0"
            bdec = {**dec, "id": "d-0", "kind": "baseline_low", "patch_version": None, "parent_version": "bb-v0", "recommendation": "", "change_log": [], "words_before": 0, "words_after": 0}
            state["run"] = base_run(status="awaiting_decision", stage="baseline", pending_decision=bdec)
            state["events"] = [ev(1, "stage_end", "baseline", {"pass_rate": 0.4333, "eval_run_id": ev_id, "below_threshold": True}, 0, None)]
            page.reload(); page.wait_for_selector("text=Failed golden items"); page.wait_for_timeout(1200)
            page.screenshot(path=str(OUT / "decision-baseline.png"), full_page=True)
            page.click("button:has-text('Continue anyway')"); page.wait_for_timeout(500)
            assert state["posted"][-1] == {"action": "continue"}
        # no run
        sw, cw = page.evaluate("[document.documentElement.scrollWidth, document.documentElement.clientWidth]")
        if sw > cw: fails.append(f"{w}: horizontal scroll {sw}>{cw}")
        fails += [f"{w}: {e}" for e in errs if "Failed to load resource" not in e]
        ctx.close()
    b.close()
print("FAIL" if fails else "OK", fails)
