"""Shared mock helpers for the P-C playwright checks (mocks live only here, never in the app)."""
import json, re, urllib.request

API = "http://127.0.0.1:8000"
RID = "22222222-2222-2222-2222-222222222222"

def real(path):
    with urllib.request.urlopen(API + path) as r:
        return json.load(r)

def j(route, status, body):
    route.fulfill(status=status, content_type="application/json", body=json.dumps(body))

def base_run(**kw):
    run = {"id": RID, "status": "running", "config": {"start_version": "bb-v0", "rounds": 3, "attempts": 2, "parallel": 10, "max_llm_calls": 1800, "baseline_min_pass": 0.6, "suite_id": "live-lite", "personas": ["P01", "P02"], "target_id": "own"},
           "start_version": "bb-v0", "current_version": "bb-v0", "promoted_version": None, "current_round": 1, "current_attempt": 1, "stage": "patch",
           "started_at": "2026-11-19T20:00:00Z", "ended_at": None, "error": None, "summary": None, "pending_decision": None, "rounds": [],
           "campaign_ids": {}, "calls_used": 412, "calls_cap": 1800, "target_id": "own"}
    run.update(kw)
    return run

def install(page, state):
    """state: dict with 'run' (Run), 'events' (list), 'decide' (callable(body)->(status, json)) and optional 'readiness' (dict by version)."""
    def run_route(route):
        return j(route, 200, state["run"])
    def runs_list(route):
        if route.request.method == "POST": return j(route, 500, {"error": {"code": "MOCK", "message": "never start real runs"}})
        return j(route, 200, {"items": [state["run"]]})
    def events(route):
        return j(route, 200, {"events": state["events"], "last_id": state["events"][-1]["id"] if state["events"] else 0})
    def decide(route):
        body = route.request.post_data_json
        state.setdefault("posted", []).append(body)
        status, payload = state["decide"](body)
        return j(route, status, payload)
    page.route(re.compile(r".*/api/runs$"), runs_list)
    page.route(re.compile(rf".*/api/runs/{RID}$"), run_route)
    page.route(re.compile(rf".*/api/runs/{RID}/events.*"), events)
    page.route(re.compile(rf".*/api/runs/{RID}/decisions/.*"), decide)
    page.route(re.compile(rf".*/api/runs/{RID}/stream.*"), lambda r: r.abort())
    if "readiness" in state:
        def ready(route):
            ver = route.request.url.split("/readiness/")[1].split("/")[0].split("?")[0]
            if route.request.method == "POST":
                state["signed"] = True
                state["signed_by"] = route.request.post_data_json
            r = state["readiness"](ver, state.get("signed", False))
            return j(route, 200, r)
        page.route(re.compile(r".*/api/readiness/.*"), ready)

def ev(i, kind, stage, payload, round_=1, attempt=None):
    return {"id": i, "run_id": RID, "ts": f"2026-11-19T20:0{i % 10}:00Z", "round": round_, "attempt": attempt, "stage": stage, "kind": kind, "payload": payload}
