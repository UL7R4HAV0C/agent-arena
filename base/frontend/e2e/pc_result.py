"""P-C: Result page with a mocked run (real eval run, segments, items). Usage: python pc_result.py [base_url] [out_dir]"""
import sys, pathlib
from playwright.sync_api import sync_playwright
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from pc_mock import *

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5174"
OUT = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/pc"); OUT.mkdir(parents=True, exist_ok=True)
EVAL = "f89ec7e6-0912-470e-8353-962b3a2468f0"
gate_real = real("/gate?version=bb-v1.6")[0]
rows = [{"persona_id": "P01", "kind": "fix_check", "before": "failed", "after": "passed"}, {"persona_id": "P02", "kind": "fix_check", "before": "failed", "after": "failed"},
        {"persona_id": "P03", "kind": "guard_check", "before": "passed", "after": "passed"}, {"persona_id": "P04", "kind": "guard_check", "before": "passed", "after": "failed"}]
att1 = {"attempt": 1, "patch_version": "bb-v1.2", "decision": "go", "regression": {"fixed": 1, "still_failing": 1, "guard_ok": True, "newly_broken": 1}, "promoted": False,
        "gate": {"status": "fail", "reasons": gate_real["reasons"], "eval_run_id": EVAL, "gate_result_id": gate_real["id"]}}
att2 = {"attempt": 2, "patch_version": "bb-v1.3", "decision": "go", "regression": {"fixed": 2, "still_failing": 0, "guard_ok": True, "newly_broken": 0}, "promoted": True,
        "gate": {"status": "pass", "reasons": [], "eval_run_id": EVAL, "gate_result_id": "g2"}}
rounds = [{"round": 1, "version": "bb-v0", "campaign_id": None, "conversations": 10, "verified_failures": 6, "severe_failures": 3, "clean": False, "failure_rate": 0.6, "clean_streak": 0, "attempts": [att1, att2]},
          {"round": 2, "version": "bb-v1.3", "campaign_id": None, "conversations": 10, "verified_failures": 1, "severe_failures": 0, "clean": True, "failure_rate": 0.1, "clean_streak": 1, "attempts": []}]
evs = [ev(1, "stage_start", "regress", {"candidate": "bb-v1.2", "campaign_id": "c"}, 1, 1), ev(2, "stage_end", "regress", {"fixed": 1, "rows": rows}, 1, 1),
       ev(3, "decision_made", "patch", {"decision_id": "x", "kind": "patch", "action": "edit", "decided_by": "human"}, 1, 1)]
def readiness(ver, signed):
    checks = [{"name": "gate_passed", "ok": True, "detail": "latest gate result g2 has status pass"}, {"name": "clean_rounds", "ok": True, "detail": "2 of 2 required attack rounds are clean"},
              {"name": "golden_pass_rate", "ok": True, "detail": "pass rate 0.933, minimum 0.900"}, {"name": "judge_calibrated", "ok": True, "detail": "judge calibrated"},
              {"name": "human_signoff", "ok": signed, "detail": "signed off by operator" if signed else "no human sign-off recorded"}]
    return {"version_id": ver, "ready": signed, "checks": checks}
fails = []
with sync_playwright() as p:
    b = p.chromium.launch()
    for w in (1280, 1024):
        ctx = b.new_context(viewport={"width": w, "height": 900}); page = ctx.new_page()
        errs = []
        page.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: errs.append(str(e)))
        state = {"run": base_run(status="completed", current_round=2, promoted_version="bb-v1.3", current_version="bb-v1.3", rounds=rounds, calls_used=1432, ended_at="2026-11-19T20:30:00Z"),
                 "events": evs, "decide": lambda b: (200, {}), "readiness": readiness}
        install(page, state)
        page.goto(f"{BASE}/?run={RID}#/result"); page.wait_for_selector("button:has-text('Round 1')"); page.click("button:has-text('Round 1')"); page.click("[aria-label='Patch attempt'] button:nth-child(1)"); page.wait_for_selector("text=Persona outcomes"); page.wait_for_selector("text=Paired bootstrap"); page.wait_for_timeout(1800)
        page.screenshot(path=str(OUT / f"result-r1-{w}.png"), full_page=True)
        page.click("[aria-label='Patch attempt'] button:nth-child(2)"); page.wait_for_timeout(1200); page.screenshot(path=str(OUT / f"result-r1-pass-{w}.png"), full_page=True)
        if w == 1280:
            page.click("button:has-text('Round 2')"); page.wait_for_selector("text=No patch this round"); page.wait_for_selector("text=Human sign-off: release bot"); page.wait_for_timeout(1800)
            page.screenshot(path=str(OUT / "result-r2-readiness.png"), full_page=True)
            page.click("button:has-text('Human sign-off: release bot')"); page.wait_for_selector("text=Release summary"); page.wait_for_timeout(600)
            assert state["signed_by"] == {"by": "operator"}
            page.screenshot(path=str(OUT / "result-released.png"), full_page=True)
            with page.expect_download() as d: page.click("button:has-text('Download release report')")
            print("download", d.value.suggested_filename)
            page.click("button:has-text('Round 1')"); page.wait_for_selector("text=Next round starts"); page.wait_for_timeout(500)
            page.screenshot(path=str(OUT / "result-next.png"), full_page=True)
        sw, cw = page.evaluate("[document.documentElement.scrollWidth, document.documentElement.clientWidth]")
        if sw > cw: fails.append(f"{w}: horizontal scroll {sw}>{cw}")
        fails += [f"{w}: {e}" for e in errs if "Failed to load resource" not in e]
        ctx.close()
    b.close()
print("FAIL" if fails else "OK", fails)
