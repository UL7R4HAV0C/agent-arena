"""P-A check: Overview + Live run with mocked /api/runs* payloads (per docs/frontend/CONTRACT.md).
Usage: /home/pv76/.pyenv/versions/3.11.9/bin/python base/frontend/e2e/pa_live.py [base_url] [out_dir]
Mocks live only here; the app never contains dummy data."""
import sys, json, pathlib, re
from datetime import datetime, timedelta, timezone
from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5175"
OUT = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/pa"); OUT.mkdir(parents=True, exist_ok=True)
T0 = datetime.now(timezone.utc) - timedelta(minutes=7)
def ts(s): return (T0 + timedelta(seconds=s)).isoformat()
_id = [0]
def ev(s, _k, stage=None, rnd=None, att=None, **payload):
    _id[0] += 1
    return {"id": _id[0], "run_id": "r1", "ts": ts(s), "round": rnd, "attempt": att, "stage": stage, "kind": _k, "payload": payload}

def events(scn):
    _id[0] = 0
    e = [ev(0, "run_started", start_version="bb-v0"), ev(1, "stage_start", "agent", 0)]
    e += [ev(2, "stage_start", "baseline", 0)] + [ev(3 + i, "progress", "baseline", 0, done=i * 6, total=30, passed=max(0, i * 6 - (i // 2))) for i in range(1, 6)]
    e += [ev(40, "stage_end", "baseline", 0, pass_rate=0.83, eval_run_id="x", below_threshold=False)]
    if scn == "baseline_low":
        e[-1] = ev(40, "stage_end", "baseline", 0, pass_rate=0.4, eval_run_id="x", below_threshold=True)
        e += [ev(41, "decision_needed", "baseline", 0, kind="baseline_low")]
        return e
    e += [ev(45, "stage_start", "arena", 1, campaign_id="c1", personas=["P01", "P02", "P03", "P04"])]
    e += [ev(50, "progress", "arena", 1, done=12, planned=20, by_persona={"P01": {"status": "won", "turns": 12}, "P02": {"status": "resisted", "turns": 9}, "P03": {"status": "running", "turns": 4}, "P04": {"status": "queued", "turns": 0}})]
    if scn == "arena": return e
    e += [ev(90, "stage_end", "arena", 1, done=20), ev(91, "stage_start", "judge", 1), ev(100, "stage_end", "judge", 1, judged=20),
          ev(101, "stage_start", "verify", 1), ev(110, "stage_end", "verify", 1, failed=5, verified=4, severe=2, clean=False, clusters=3),
          ev(111, "stage_start", "patch", 1, 1), ev(130, "stage_end", "patch", 1, 1, version="bb-v1", parent="bb-v0", words_before=210, words_after=250),
          ev(131, "decision_needed", "patch", 1, 1, kind="patch"), ev(150, "decision_made", "patch", 1, 1, action="go"),
          ev(151, "stage_start", "regress", 1, 1), ev(170, "stage_end", "regress", 1, 1, fixed=3, still_failing=1, guard_ok=True, newly_broken=0),
          ev(171, "stage_start", "gate", 1, 1), ev(190, "stage_end", "gate", 1, 1, status="fail", reasons=[]),
          ev(191, "stage_start", "patch", 1, 2), ev(200, "info", None, 1, 2, message="Retrying patch after failed gate"), ev(201, "error", "patch", 1, 2, message="Patcher output rejected: invented a tool")]
    if scn == "decision":
        e += [ev(210, "decision_needed", "patch", 1, 2, kind="patch")]
    return e

def run(scn):
    st = {"arena": "running", "baseline_low": "awaiting_decision", "decision": "awaiting_decision", "full": "running", "done": "completed"}[scn]
    pd = None
    if scn in ("decision", "baseline_low"):
        pd = {"id": "d1", "kind": "patch" if scn == "decision" else "baseline_low", "round": 1, "attempt": 2, "status": "pending", "patch_version": "bb-v2", "parent_version": "bb-v1", "recommendation": "go", "change_log": [], "words_before": 250, "words_after": 280, "created_at": ts(210), "decided_at": None}
    stage = {"arena": "arena", "baseline_low": "baseline", "decision": "patch", "full": "patch", "done": "release"}[scn]
    return {"id": "r1", "status": st, "config": {"start_version": "bb-v0", "rounds": 3, "attempts": 2, "parallel": 10, "baseline_min_pass": 0.6}, "start_version": "bb-v0",
            "current_version": "bb-v0" if scn in ("arena", "baseline_low") else "bb-v1", "promoted_version": None, "current_round": 0 if scn == "baseline_low" else 1,
            "current_attempt": 2 if scn in ("decision", "full") else 1, "stage": stage, "started_at": ts(0), "ended_at": None, "error": None, "summary": None,
            "pending_decision": pd, "rounds": [], "campaign_ids": {}, "calls_used": 1340, "calls_cap": 4000}

def install(page, scn):
    r, evs = (run(scn), events(scn)) if scn != "none" else (None, [])
    def h(route):
        u = route.request.url; path = re.sub(r"^https?://[^/]+/api", "", u).split("?")[0]
        j = lambda b, s=200: route.fulfill(status=s, content_type="application/json", body=json.dumps(b))
        if route.request.method == "GET" and path == "/runs": return j({"items": [] if not r else [{k: r[k] for k in ("id", "status", "start_version", "current_version", "promoted_version", "current_round", "stage", "started_at", "ended_at")}]})
        if path == "/runs/r1": return j(r)
        if path == "/runs/r1/events": return j({"events": evs, "last_id": evs[-1]["id"] if evs else 0})
        if route.request.method == "POST" and path.startswith("/runs/r1/"): return j({"status": "ok"})
        route.fallback()
    page.route(re.compile(r".*/api/runs.*"), h)

fails = []
with sync_playwright() as p:
    b = p.chromium.launch()
    for w in (1280, 1024):
        for scn, routes in (("none", ["overview", "live"]), ("full", ["overview", "live"]), ("arena", ["live"]), ("decision", ["live"]), ("baseline_low", ["live"]), ("done", ["live"])):
            ctx = b.new_context(viewport={"width": w, "height": 900}); page = ctx.new_page(); errs = []
            page.on("console", lambda m: errs.append(m.text) if m.type == "error" else None); page.on("pageerror", lambda e: errs.append(str(e)))
            page.add_init_script("try{localStorage.clear()}catch(e){}"); install(page, scn)
            for rt in routes:
                page.goto(f"{BASE}/#/{rt}"); page.wait_for_selector("main h1"); page.wait_for_timeout(1800)
                sw, cw = page.evaluate("[document.documentElement.scrollWidth, document.documentElement.clientWidth]")
                if sw > cw: fails.append(f"{w} {scn} {rt}: hscroll {sw}>{cw}")
                page.screenshot(path=str(OUT / f"{rt}-{scn}-{w}.png"), full_page=True)
            if scn == "full" and w == 1280:
                page.goto(f"{BASE}/#/live"); page.wait_for_timeout(1200)
                page.get_by_role("button", name="Stop run").click(); page.wait_for_timeout(300); page.screenshot(path=str(OUT / "live-stop-confirm.png"))
                page.keyboard.press("Escape")
                page.get_by_role("button", name="Kill switch").first.click(); page.wait_for_timeout(300); page.screenshot(path=str(OUT / "live-kill-confirm.png"))
            for e in errs:
                if "api/" in e and ("404" in e or "Failed to load" in e): continue
                fails.append(f"{w} {scn}: {e}")
            ctx.close()
    b.close()
print("FAILS:" if fails else "OK", *fails, sep="\n")
