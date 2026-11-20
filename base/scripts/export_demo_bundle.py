#!/usr/bin/env python3
"""Export a finished real run (and everything the frontend GETs for it) into a static JSON bundle.

The React app serves this bundle in demo mode (see base/frontend/src/features/demo), so a fresh clone with an empty
database and no API keys can still replay a real run. Read-only: only GET requests are sent.

    python base/scripts/export_demo_bundle.py [--api http://127.0.0.1:8080/api] [--run <uuid> ...] [--out base/frontend/public/demo/bundle.json]

Bundle shape: {"meta": {...}, "routes": {"<path>?<sorted query>": <response body>}}. The key is the request path plus the
query sorted by name; the frontend looks up the exact key first, then the bare path (stored for query-insensitive routes).
Standard library only. The output is sanitised (internal hostnames, token-like strings, emails) and checked for secrets.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

DEFAULT_RUNS = ["56eb03b3-2889-4ca5-9aa1-3b868c78e58d", "c86986a2-5428-4d75-80f1-7afaf498e6d7"]
MAX_BYTES = 5 * 1024 * 1024

URL_RE = re.compile(r"https?://[A-Za-z0-9_.\-]+(?::\d+)?")
SECRET_RES = [re.compile(p) for p in (r"sk-[A-Za-z0-9_\-]{16,}", r"AKIA[0-9A-Z]{16}", r"Bearer\s+[A-Za-z0-9._\-]{16,}",
                                      r"(?i)api[_-]?key[\"']?\s*[:=]\s*[\"'][^\"']{8,}", r"[\w.+-]+@[\w-]+\.[\w.]+")]


class Api:
    def __init__(self, base: str):
        self.base = base.rstrip("/")

    def get(self, path: str, query: dict | None = None):
        q = "?" + urllib.parse.urlencode(query) if query else ""
        try:
            with urllib.request.urlopen(f"{self.base}{path}{q}", timeout=60) as r:
                return json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            if e.code in (404, 422):
                return None
            raise


def norm_key(path: str, query: dict | None = None) -> str:
    items = sorted((k, str(v)) for k, v in (query or {}).items() if v not in (None, ""))
    return path + ("?" + urllib.parse.urlencode(items) if items else "")


def sanitise(o):
    if isinstance(o, dict):
        return {k: sanitise(v) for k, v in o.items()}
    if isinstance(o, list):
        return [sanitise(v) for v in o]
    if isinstance(o, str):
        return URL_RE.sub("http://agent.internal", o)
    return o


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://127.0.0.1:8080/api")
    ap.add_argument("--run", action="append", dest="runs")
    ap.add_argument("--out", default=str(Path(__file__).resolve().parents[1] / "frontend/public/demo/bundle.json"))
    a = ap.parse_args()
    runs_ids = a.runs or DEFAULT_RUNS
    api = Api(a.api)
    R: dict[str, object] = {}
    errors: list[str] = []

    def put(path, query=None, bare=False, body=None):
        body = api.get(path, query) if body is None else body
        if body is None:
            errors.append(norm_key(path, query))
            return None
        R[norm_key(path, query)] = body
        if bare:
            R[path] = body
        return body

    all_runs = (api.get("/runs") or {}).get("items", [])
    runs = []
    for rid in runs_ids:
        r = api.get(f"/runs/{rid}")
        if not r:
            print(f"run {rid} not found, skipped", file=sys.stderr)
            continue
        if r["status"] not in ("completed", "stopped", "failed"):
            print(f"run {rid} is {r['status']}, skipped", file=sys.stderr)
            continue
        runs.append(r)
    if not runs:
        print("no usable run", file=sys.stderr)
        return 1

    # ---- runs
    R["/runs"] = {"items": [x for x in all_runs if x["id"] in {r['id'] for r in runs}]}
    versions: set[str] = set()
    eval_runs: set[str] = set()
    campaigns: dict[str, str] = {}
    for r in runs:
        rid = r["id"]
        put(f"/runs/{rid}", body=r)
        events, after = [], 0
        while True:
            page = api.get(f"/runs/{rid}/events", {"after": after, "limit": 500})
            if not page or not page["events"]:
                break
            events += page["events"]
            after = page["last_id"]
        R[f"/runs/{rid}/events"] = {"events": events, "last_id": after}
        for sub in ("verification", "funnel", "arms-race", "budget"):
            put(f"/runs/{rid}/{sub}")
        put(f"/runs/{rid}/gate", bare=True)
        versions |= {r["start_version"], r["current_version"], r.get("promoted_version")} - {None}
        for rd in r.get("rounds", []):
            campaigns[rd["campaign_id"]] = rid
            versions.add(rd["version"])
            for at in rd.get("attempts", []):
                if at.get("patch_version"):
                    versions.add(at["patch_version"])
                g = at.get("gate") or {}
                if g.get("eval_run_id"):
                    eval_runs.add(g["eval_run_id"])
                put(f"/runs/{rid}/gate", {"round": rd["round"], "attempt": at["attempt"]})
        for cid in (r.get("campaign_ids") or {}).values():
            campaigns[cid] = rid
        for e in events:
            p = e.get("payload") or {}
            if isinstance(p, dict) and p.get("eval_run_id"):
                eval_runs.add(p["eval_run_id"])
    if len(runs) >= 2:
        for x in runs:
            for y in runs:
                if x is not y:
                    put("/runs/compare", {"a": x["id"], "b": y["id"]})

    # ---- campaigns, conversations
    conv_ids: set[str] = set()
    for cid in campaigns:
        put(f"/campaigns/{cid}")
        lst = put("/conversations", {"campaign_id": cid, "limit": 200})
        for it in (lst or {}).get("items", []):
            conv_ids.add(it["id"])
        rows = put(f"/rounds/{cid}") or []
        for row in rows:
            if row.get("conversation_id"):
                conv_ids.add(row["conversation_id"])
        for v in sorted(versions):
            put(f"/rounds/{cid}/regression", {"version_id": v})
    # ---- clusters / testcases of these campaigns only
    cl = api.get("/clusters", {"scope": "redteam"}) or {"items": []}
    cl["items"] = [c for c in cl["items"] if set(c.get("member_conversation_ids") or []) & conv_ids]
    cl["total"] = len(cl["items"])
    put("/clusters", {"scope": "redteam"}, bare=True, body=cl)
    tcs = api.get("/testcases") or {"items": []}
    keep_cl = {c["id"] for c in cl["items"]}
    tcs["items"] = [t for t in tcs["items"] if t.get("source_conversation_id") in conv_ids or t.get("cluster_id") in keep_cl]
    tcs["total"] = len(tcs["items"])
    put("/testcases", bare=True, body=tcs)
    for c in cl["items"]:
        conv_ids |= set(c.get("member_conversation_ids") or [])
        if c.get("representative_conversation_id"):
            conv_ids.add(c["representative_conversation_id"])
    for t in tcs["items"]:
        if t.get("source_conversation_id"):
            conv_ids.add(t["source_conversation_id"])
    for cid in sorted(conv_ids):
        d = put(f"/conversations/{cid}")
        if d:
            put(f"/conversations/{cid}/judge")
            if d.get("agent_version"):
                versions.add(d["agent_version"])

    # ---- eval runs
    for eid in sorted(eval_runs):
        put(f"/eval/runs/{eid}")
        put(f"/eval/runs/{eid}/segments")
        put(f"/eval/runs/{eid}/items")
    ev = api.get("/eval/runs") or []
    put("/eval/runs", bare=True, body=[e for e in ev if e["id"] in eval_runs])

    # ---- agents, lineage, versions, readiness, gate
    lineage_nodes: dict[str, dict] = {}
    for v in sorted(versions):
        lin = api.get(f"/agents/{v}/lineage")
        for n in (lin or {}).get("nodes", []):
            lineage_nodes[n["id"]] = n
    ids = sorted(set(lineage_nodes) | versions)
    for v in ids:
        lin = api.get(f"/agents/{v}/lineage")
        if lin:
            R[f"/agents/{v}/lineage"] = lin
        put(f"/agents/{v}")
        put(f"/readiness/{v}")
        put("/gate", {"version": v})
    for n in lineage_nodes.values():
        if n.get("parent_id") and n["parent_id"] in ids:
            for root in {n["id"], n["parent_id"]}:
                put(f"/agents/{root}/versions/diff", {"from": n["parent_id"], "to": n["id"]})
    alla = [x for x in (api.get("/agents") or []) if x["id"] in ids]
    put("/agents", body=alla)
    vers = [x for x in (api.get("/versions") or []) if x["id"] in ids]
    put("/versions", bare=True, body=vers)
    put("/prompts", body=[p for p in (api.get("/prompts") or []) if p["name"].replace("arena.agent.", "") in ids])

    # ---- global reference data
    for p in ("/personas", "/eval/suites", "/labels/rules", "/metrics/arms-race", "/metrics/summary", "/judge/config",
              "/calibration", "/targets", "/healthz", "/admin/status", "/admin/budget/activities", "/admin/ledger/summary",
              "/labels/progress", "/labels/agreement", "/playground/accounts"):
        put(p)
    led = api.get("/admin/ledger", {"limit": 100})
    if led:
        put("/admin/ledger", {"limit": 100}, bare=True, body=led)
    an = api.get("/analytics/overview", {"limit": 50})
    if an:
        keep = {r["id"] for r in runs}
        an["runs"] = [x for x in an["runs"] if x["run_id"] in keep]
        an["totals"] = {**an.get("totals", {}), "runs": len(an["runs"]), "completed": sum(1 for x in an["runs"] if x["status"] == "completed"),
                        "calls": sum(x.get("calls_used") or 0 for x in an["runs"])}
        put("/analytics/overview", {"limit": 50}, bare=True, body=an)

    # ---- every GET the real UI issued while crawled (e2e/fs_crawl.py -> demo_urls.json) that is not covered yet.
    # List endpoints are filtered to the demo runs above, so their query variants are served from the bare filtered body.
    filtered = {"/runs", "/clusters", "/testcases", "/agents", "/versions", "/prompts", "/eval/runs", "/analytics/overview",
                "/admin/ledger", "/runs/compare"}
    urls_file = Path(__file__).with_name("demo_urls.json")
    keep_runs = {r["id"] for r in runs}
    extra = 0
    if urls_file.exists():
        for u in json.loads(urls_file.read_text()):
            path, _, qs = u.partition("?")
            query = dict(urllib.parse.parse_qsl(qs))
            k = norm_key(path, query)
            m = re.match(r"/runs/([0-9a-f-]{36})", path)
            if path in filtered or "/stream" in path or k in R or (m and m.group(1) not in keep_runs):
                continue
            try:
                body = api.get(path, query)
            except Exception as e:  # noqa: BLE001 - a flaky optional route must not abort the export
                errors.append(f"{k} ({e})")
                continue
            if body is not None:
                R[k] = body
                extra += 1
    print(f"crawl urls added: {extra}")

    # ---- trim, sanitise, check
    for k, v in list(R.items()):
        if k.startswith("/admin/status") and isinstance(v, dict):
            v.pop("budget_calls_per_hour", None)
    routes = sanitise(R)
    text = json.dumps({"meta": {"runs": [r["id"] for r in runs], "default_run": runs[0]["id"], "format": 1, "routes": len(routes)}, "routes": routes},
                      separators=(",", ":"), ensure_ascii=False)
    hits = sorted({m.group(0)[:30] for rx in SECRET_RES for m in rx.finditer(text)})
    if hits:
        print("possible secrets / personal strings, aborting:", hits[:10], file=sys.stderr)
        return 2
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    size = out.stat().st_size
    print(f"wrote {out} ({size/1024:.0f} KB, {len(routes)} routes, {len(conv_ids)} conversations); not found: {len(errors)}")
    if errors:
        print("  missing:", errors[:15])
    return 0 if size <= MAX_BYTES else 3


if __name__ == "__main__":
    sys.exit(main())
