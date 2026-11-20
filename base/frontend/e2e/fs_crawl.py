"""Crawl the real UI for the demo runs and record every /api GET it issues -> base/scripts/demo_urls.json.
Writes are aborted (GET only). Usage (WSL): /home/pv76/.pyenv/versions/3.11.9/bin/python base/frontend/e2e/fs_crawl.py [base_url] [out.json]
Run it against the app WITHOUT demo mode, on a database that holds the demo runs (the export script reads demo_urls.json)."""
import json, sys, pathlib
from urllib.parse import urlparse, parse_qsl, urlencode
from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8080"
OUT = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else pathlib.Path(__file__).resolve().parents[2] / "scripts/demo_urls.json")
RUNS = ["56eb03b3-2889-4ca5-9aa1-3b868c78e58d", "c86986a2-5428-4d75-80f1-7afaf498e6d7"]
ROUTES = ["overview", "new", "live", "arena", "findings", "decision", "result", "report", "label", "agents", "prompts", "playground", "compare", "versions", "analytics", "settings"]
SKIP = ("stop", "kill", "pause", "resume", "disarm", "delete", "submit", "send", "start run", "launch", "sign off", "accept", "reject", "reset")
seen = set()

def norm(url):
    u = urlparse(url)
    path = u.path[len("/api"):]
    q = sorted((k, v) for k, v in parse_qsl(u.query) if v != "")
    return path + ("?" + urlencode(q) if q else "")

def on_req(req):
    if "/api/" in req.url and req.method == "GET" and not req.url.endswith("/stream") and "/stream?" not in req.url:
        seen.add(norm(req.url))

with sync_playwright() as p:
    b = p.chromium.launch()
    ctx = b.new_context(viewport={"width": 1440, "height": 1000})
    page = ctx.new_page()
    page.route("**/api/**", lambda r: r.abort() if r.request.method != "GET" else r.continue_())
    page.on("request", on_req)
    for rid in RUNS:
        for r in ROUTES:
            page.goto(f"{BASE}/?run={rid}#/{r}")
            page.wait_for_selector("main h1", timeout=15000)
            page.wait_for_timeout(1500)
            n = page.locator("main [role=tab], main button, main [role=button], main tr, main summary").count()
            for i in range(min(n, 60)):
                try:
                    el = page.locator("main [role=tab], main button, main [role=button], main tr, main summary").nth(i)
                    t = (el.inner_text(timeout=300) or "").strip().lower()[:40]
                    if any(s in t for s in SKIP) or not el.is_visible():
                        continue
                    el.click(timeout=800)
                    page.wait_for_timeout(250)
                    page.keyboard.press("Escape")
                except Exception:
                    pass
            page.goto(f"{BASE}/?run={rid}#/{r}")
        # replay
        page.goto(f"{BASE}/?run={rid}#/overview")
        page.wait_for_timeout(1000)
        for t in ("Replay the latest run", "Replay"):
            try:
                page.get_by_role("button", name=t).first.click(timeout=2000); break
            except Exception:
                pass
        page.wait_for_timeout(3000)
    b.close()
OUT.write_text(json.dumps(sorted(seen), indent=1))
print(len(seen), "urls ->", OUT)
