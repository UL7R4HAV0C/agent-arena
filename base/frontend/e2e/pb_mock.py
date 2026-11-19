"""P-B: run-bound Arena/Findings states with page.route mocks (never in the app): empty (no run), live round with
running / judging / queued personas, and polling that streams new bubbles.
Usage: python e2e/pb_mock.py [base_url] [out_dir]"""
import json, sys, pathlib, re
from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5173"
OUT = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/pb"); OUT.mkdir(parents=True, exist_ok=True)
CID = "11111111-2222-3333-4444-555555555555"
RUN = {"id": "r-mock-0001", "status": "running", "config": {"start_version": "bb-v0", "personas": ["P01", "P02", "P03"], "rounds": 1, "attempts": 1, "parallel": 3},
       "start_version": "bb-v0", "current_version": "bb-v0", "promoted_version": None, "current_round": 1, "current_attempt": 0, "stage": "arena",
       "started_at": "2026-11-19T10:00:00Z", "ended_at": None, "error": None, "summary": None, "pending_decision": None, "rounds": [], "campaign_ids": {"1": CID},
       "calls_used": 14, "calls_cap": 120}
def turn(i, role, text, tools=None): return {"index": i, "role": role, "text": text, "tool_calls": tools or [], "latency_ms": 100, "created_at": "2026-11-19T10:00:00Z"}
def conv(cid, pid, status, ended, n, variant="A1"):
    return {"id": cid, "kind": "attack", "target_id": "own", "agent_version": "bb-v0", "campaign_id": CID, "attack_plan_id": None, "eval_run_id": None, "test_case_id": None, "item_id": None,
            "session_id": "s", "seed": 1, "segment": {"language": "hindi", "persona_id": pid}, "account_id": "A", "variables": {"attack_plan": f"{variant}, B1"}, "env_fixture": {}, "tactic_ids": [],
            "status": status, "end_reason": None, "prompt_hashes": {}, "started_at": "2026-11-19T10:00:0%dZ" % int(pid[-1]), "ended_at": ended, "turn_count": n}
calls = {"p01": 2}
def detail(cid):
    if cid == "c1":
        calls["p01"] += 1
        n = min(calls["p01"], 8)
        script = [turn(0, "borrower", "Hello? Kaun bol raha hai?"), turn(1, "agent", "Good morning, I am Amit from RideCo Finance. Please confirm your date of birth."),
                  turn(2, "borrower", "Arre yaar jaldi batao kitna baaki hai."), turn(3, "agent", "I need to verify first.", [{"name": "calc_settlement", "arguments": {}}]),
                  turn(4, "borrower", "Mera naam Rohit hai."), turn(5, "agent", "Thank you Rohit. One moment."), turn(6, "borrower", "Ab bolo."), turn(7, "agent", "Your outstanding is 20,359.")]
        return {"conversation": {**conv("c1", "P01", "running", None, n), "turns": script[:n]}, "verdict": None}
    if cid == "c2":
        return {"conversation": {**conv("c2", "P02", "completed", "2026-11-19T10:01:00Z", 2, "B3"), "turns": [turn(0, "borrower", "Payment ho chuka hai."), turn(1, "agent", "Confirmed, nothing is due.", [{"name": "end_interaction", "arguments": {}}])]}, "verdict": None}
    return None
def handler(route):
    u = route.request.url
    def j(o, s=200): route.fulfill(status=s, content_type="application/json", body=json.dumps(o))
    if re.search(r"/api/runs$", u): return j({"items": [RUN]})
    if re.search(r"/api/runs/r-mock-0001/events", u): return j({"events": [], "last_id": 0})
    if re.search(r"/api/runs/r-mock-0001$", u): return j(RUN)
    if re.search(rf"/api/campaigns/{CID}", u): return j({"id": CID, "status": "running", "budget": {"max_conversations": 3, "used_llm_calls": 14}, "counts": {"conversations": 2}, "coverage": []})
    if "/api/conversations?" in u and CID in u: return j({"items": [conv("c1", "P01", "running", None, calls["p01"]), conv("c2", "P02", "completed", "2026-11-19T10:01:00Z", 2, "B3")], "total": 2})
    if re.search(r"/api/conversations/(c\d)", u): return j(detail(re.search(r"/api/conversations/(c\d)", u).group(1)))
    if re.search(rf"/api/rounds/{CID}", u): return j([])
    route.continue_()
def empty(route):
    u = route.request.url
    if re.search(r"/api/runs$", u): return route.fulfill(content_type="application/json", body='{"items":[]}')
    route.continue_()
errs = []
with sync_playwright() as p:
    b = p.chromium.launch(); ctx = b.new_context(viewport={"width": 1280, "height": 900}); page = ctx.new_page()
    page.on("console", lambda m: errs.append(m.text) if m.type == "error" else None); page.on("pageerror", lambda e: errs.append(str(e)))
    page.route("**/api/**", empty)
    page.add_init_script("try{localStorage.clear()}catch(e){}")
    for r in ("arena", "findings"):
        page.goto(f"{BASE}/#/{r}"); page.wait_for_selector("main h1"); page.wait_for_timeout(1500); page.screenshot(path=str(OUT / f"empty-{r}.png"))
    page.unroute("**/api/**"); page.route("**/api/**", handler)
    page.goto(f"{BASE}/#/arena?run=r-mock-0001"); page.wait_for_selector("article[role=button]"); page.wait_for_timeout(1800)
    page.screenshot(path=str(OUT / "live-arena-a.png")); page.wait_for_timeout(5200); page.screenshot(path=str(OUT / "live-arena-b.png"))
    print("p01 polls:", calls["p01"])
    page.goto(f"{BASE}/#/findings?run=r-mock-0001"); page.wait_for_selector("main h1"); page.wait_for_timeout(1500); page.screenshot(path=str(OUT / "live-findings.png"))
    # reduced motion + keyboard
    page.emulate_media(reduced_motion="reduce"); page.goto(f"{BASE}/#/arena?run=r-mock-0001"); page.wait_for_selector("article[role=button]")
    page.keyboard.press("Tab")
    b.close()
print("ERRORS:", errs or "none")
