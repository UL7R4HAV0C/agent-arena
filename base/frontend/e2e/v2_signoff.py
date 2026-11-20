"""V-2: sign-off flow end to end with the API mocked via page.route (no LLM, no real writes).
Scenarios: (1) four checks fail -> sign-off locked + plain explanation; (2) all four automated checks ok -> name field, button enabled only
with a name, POST signoff, success state, release summary (version, prompt hash, rounds, failure-rate trend, calls, markdown); (3) signoff 409 -> error banner.
Usage: /home/pv76/.pyenv/versions/3.11.9/bin/python base/frontend/e2e/v2_signoff.py [base_url]"""
import copy, json, pathlib, sys
from playwright.sync_api import sync_playwright
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from v1_lib import api, OUT

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8080"
REAL = "31af09bc-be1a-48b5-b0e6-6a291753d9d3"
VERSION = "bb-v1.9"
_, real = api(f"/runs/{REAL}")
_, agent = api(f"/agents/{VERSION}")
HASH = agent["config_hash"]
run = copy.deepcopy(real)
run.update(status="completed", promoted_version=VERSION, current_version=VERSION, calls_used=88, calls_cap=120)
r1 = run["rounds"][0]
r1["attempts"][0]["promoted"] = True
r1["attempts"][0]["gate"]["status"] = "pass"; r1["attempts"][0]["gate"]["reasons"] = []
r2 = {**r1, "round": 2, "version": VERSION, "verified_failures": 0, "severe_failures": 0, "clean": True, "failure_rate": 0.0, "clean_streak": 1, "attempts": [], "campaign_id": None}
r3 = {**r2, "round": 3, "clean_streak": 2}
run["rounds"] = [r1, r2, r3]
CHECKS = [("gate_passed", "gate pass on eval run abc"), ("clean_rounds", "2 of 2 required attack rounds are clean"), ("golden_pass_rate", "pass rate 0.933 on eval run abc, minimum 0.900"), ("judge_calibrated", "judge config calibrated (kappa 0.81)")]
state = {"signed": False, "fail": None, "post_status": 200, "posts": []}

def readiness():
    cs = [{"name": n, "ok": n != state["fail"], "detail": d if n != state["fail"] else "not met in this scenario"} for n, d in CHECKS]
    cs.append({"name": "human_signoff", "ok": state["signed"], "detail": "signed off by Priya" if state["signed"] else "no human sign-off recorded"})
    return {"version_id": VERSION, "ready": all(c["ok"] for c in cs), "checks": cs}

def on_readiness(route):
    req = route.request
    if req.method == "POST":
        body = json.loads(req.post_data or "{}"); state["posts"].append(body)
        if state["post_status"] != 200:
            return route.fulfill(status=state["post_status"], content_type="application/json", body=json.dumps({"error": {"code": "SIGNOFF_REFUSED", "message": "mocked refusal"}}))
        state["signed"] = True
        return route.fulfill(status=200, content_type="application/json", body=json.dumps(readiness()))
    return route.fulfill(status=200, content_type="application/json", body=json.dumps(readiness()))

fails = []
def check(name, cond, extra=""):
    print(("PASS" if cond else "FAIL"), name, extra)
    if not cond: fails.append(name)

def open_result(pg):
    pg.route(f"**/api/runs/{REAL}", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(run)))
    pg.route(f"**/api/readiness/{VERSION}", on_readiness)
    pg.route(f"**/api/readiness/{VERSION}/signoff", on_readiness)
    pg.goto(f"{BASE}/#/result?run={REAL}")
    pg.wait_for_selector("text=Readiness", timeout=15000)
    pg.wait_for_timeout(2200)  # the checks tick in one by one

with sync_playwright() as p:
    b = p.chromium.launch()
    errs = []
    # ---- scenario 1: one automated check fails -> locked
    ctx = b.new_context(viewport={"width": 1280, "height": 900}); pg = ctx.new_page(); pg.on("pageerror", lambda e: errs.append(str(e)))
    state.update(fail="golden_pass_rate", signed=False)
    open_result(pg)
    btn = pg.get_by_role("button", name="Sign off and release")
    check("failing: button disabled although name is filled", btn.is_disabled())
    check("failing: explanation names the unmet check", pg.get_by_text("Sign-off unlocks when the other four checks are met").count() == 1)
    check("failing: unmet check shown as not met", pg.locator("text=not met").count() >= 1)
    check("failing: summary placeholder visible, no release summary", pg.get_by_text("appears here after the sign-off").count() == 1 and pg.get_by_text("Release summary", exact=True).count() == 0)
    pg.screenshot(path=str(OUT / "v2-signoff-failing.png"), full_page=True); ctx.close()

    # ---- scenario 2: happy path
    ctx = b.new_context(viewport={"width": 1280, "height": 900}); pg = ctx.new_page(); pg.on("pageerror", lambda e: errs.append(str(e)))
    state.update(fail=None, signed=False, posts=[])
    open_result(pg)
    btn = pg.get_by_role("button", name="Sign off and release"); name = pg.get_by_label("Signed off by")
    check("ready: name field present", name.count() == 1)
    check("ready: button enabled with default name", btn.is_enabled())
    name.fill(""); check("ready: button disabled when name is empty", btn.is_disabled())
    name.fill("Priya"); check("ready: button enabled once a name is typed", btn.is_enabled())
    check("ready: help text says only a human can release", pg.get_by_text("Only a human can release").count() == 1)
    pg.screenshot(path=str(OUT / "v2-signoff-ready.png"), full_page=True)
    btn.click(); pg.wait_for_selector("text=Release summary", timeout=8000); pg.wait_for_timeout(600)
    check("signoff: POST body carries the name", state["posts"] == [{"by": "Priya"}], str(state["posts"]))
    check("signoff: success text", pg.get_by_text("Signed off. The release summary is below.").count() == 1)
    check("signoff: button now disabled, name field gone", pg.get_by_role("button", name="Sign off and release").is_disabled() and pg.get_by_label("Signed off by").count() == 0)
    check("signoff: tag reads Released", pg.get_by_text("Released", exact=True).count() >= 1)
    md = pg.locator("pre[aria-label='Release report preview']").inner_text()
    for needle, label in [(f"Version: {VERSION}", "version"), (f"Prompt hash: {HASH}", "prompt hash"), ("Rounds run: 3", "rounds"), ("Failure-rate trend: 100% -> 0% -> 0%", "trend"), ("LLM calls: 88 calls · arena 4/120", "calls"), ("Human sign-off: recorded", "signoff flag"), ("[x] human_signoff", "signoff check ticked"), ("Round 1 (", "per-round lines")]:
        check(f"markdown: {label}", needle in md, needle)
    card = pg.locator("section", has_text="prompt hash").first.inner_text()
    check("summary card: version, hash prefix, rounds, calls", VERSION in card and HASH[:10] in card and "100% → 0% → 0%" in card and "88" in card, card.replace("\n", " | ")[:200])
    with pg.expect_download() as dl:
        pg.get_by_role("button", name="Download release report").click()
    check("download: file name", dl.value.suggested_filename == f"release-{VERSION}.md", dl.value.suggested_filename)
    pg.screenshot(path=str(OUT / "v2-signoff-done.png"), full_page=True); ctx.close()

    # ---- scenario 3: server refuses
    ctx = b.new_context(viewport={"width": 1280, "height": 900}); pg = ctx.new_page(); pg.on("pageerror", lambda e: errs.append(str(e)))
    state.update(fail=None, signed=False, posts=[], post_status=409)
    open_result(pg)
    pg.get_by_role("button", name="Sign off and release").click(); pg.wait_for_selector("text=Sign-off failed", timeout=8000)
    check("refused: error banner shows the code", pg.get_by_text("SIGNOFF_REFUSED").count() >= 1)
    check("refused: no release summary", pg.get_by_text("Release summary", exact=True).count() == 0)
    ctx.close(); b.close()
check("no page errors", not errs, str(errs))
print("FAIL" if fails else "OK", fails)
sys.exit(1 if fails else 0)
