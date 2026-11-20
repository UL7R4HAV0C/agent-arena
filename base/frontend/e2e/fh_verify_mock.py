"""F-H: a mocked run in its verify stage must make ZERO requests to /api/rounds/<campaign> until verify ends. Mocks only; no real run.
Usage: python e2e/fh_verify_mock.py [base_url]"""
import json, sys, re, time
from playwright.sync_api import sync_playwright
BASE = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8080"
CID = "11111111-2222-3333-4444-555555555555"; RID = "22222222-2222-3333-4444-555555555555"
state = {"verify_end": False, "rounds_reqs": []}
def ev(i, stage, kind, payload=None): return {"id": i, "run_id": RID, "ts": "2026-11-19T10:00:%02dZ" % i, "round": 1, "attempt": None, "stage": stage, "kind": kind, "payload": payload or {}}
def events():
    e = [ev(1, "arena", "stage_start"), ev(2, "arena", "stage_end", {"conversations": 3}), ev(3, "judge", "stage_start"), ev(4, "judge", "stage_end", {"judged": 3}), ev(5, "verify", "stage_start")]
    if state["verify_end"]: e.append(ev(6, "verify", "stage_end", {"verified": 1, "clean": 2, "failed": 1, "severe": 0}))
    return e
def run():
    r = {"id": RID, "status": "running", "config": {"start_version": "bb-v0", "personas": ["P01"], "rounds": 1, "attempts": 1, "parallel": 3}, "start_version": "bb-v0", "current_version": "bb-v0", "promoted_version": None,
         "current_round": 1, "current_attempt": 0, "stage": "verify", "started_at": "2026-11-19T10:00:00Z", "ended_at": None, "error": None, "summary": None, "pending_decision": None,
         "rounds": [{"round": 1, "version": "bb-v0", "campaign_id": CID, "conversations": 3, "verified_failures": 0, "severe_failures": 0, "clean": False, "failure_rate": 0, "clean_streak": 0, "attempts": []}],
         "campaign_ids": {"1": CID}, "calls_used": 14, "calls_cap": 120}
    return r
def handler(route):
    u = route.request.url
    def j(o, s=200): route.fulfill(status=s, content_type="application/json", body=json.dumps(o))
    if re.search(rf"/api/rounds/{CID}", u):
        state["rounds_reqs"].append((state["verify_end"], u)); return j({"error": {"code": "NOT_FOUND"}}, 404) if not state["verify_end"] else j([])
    if f"/api/runs/{RID}/stream" in u: return route.fulfill(status=200, content_type="text/event-stream", body="".join(f"id: {x['id']}\nevent: message\ndata: {json.dumps(x)}\n\n" for x in events() if x['id'] > int((re.search(r'after=(\d+)', u) or [0, 0])[1])))
    if re.search(r"/api/runs$", u): return j({"items": [run()]})
    if re.search(rf"/api/runs/{RID}/events", u): return j({"events": events(), "last_id": len(events())})
    if re.search(rf"/api/runs/{RID}$", u): return j(run())
    if "/api/conversations?" in u: return j({"items": [], "total": 0})
    if re.search(rf"/api/campaigns/{CID}", u): return j({"id": CID, "status": "running", "budget": {}, "counts": {"conversations": 3}, "coverage": []})
    route.continue_()
errs = []; fails = []
with sync_playwright() as p:
    b = p.chromium.launch(); page = b.new_context(viewport={"width": 1280, "height": 900}).new_page()
    page.on("console", lambda m: errs.append(m.text) if m.type == "error" else None); page.on("pageerror", lambda e: errs.append(str(e)))
    page.on("response", lambda r: fails.append(f"{r.status} {r.url}") if r.status >= 400 else None)
    page.route("**/api/**", handler)
    for r in ("arena", "findings", "overview", "result"):
        page.goto(f"{BASE}/#/{r}?run={RID}"); page.wait_for_timeout(3500)
    before = len([x for x in state["rounds_reqs"] if not x[0]])
    state["verify_end"] = True; page.goto(f"{BASE}/#/arena?run={RID}"); page.wait_for_timeout(9000)
    after = len([x for x in state["rounds_reqs"] if x[0]])
    b.close()
print("rounds requests before verify end:", before, "| after:", after, "| 4xx on /rounds:", fails, "| console errors:", errs or "none")
sys.exit(0 if before == 0 and not errs else 1)
