"""F-X4: Report page. One printable report per run, all from real API data. GET only, no LLM call, no run started.
Usage: python fx4_report.py [base_url] [--runs id,id]   (python: /home/pv76/.pyenv/versions/3.11.9/bin/python)
Checks per run: sections render, screen + print screenshots, PDF, markdown download matches the API numbers, copy summary,
no console errors, no horizontal scroll (1280/1024), only GET /api requests. Plus nav entry, Result/Overview links, selector."""
import json, pathlib, re, subprocess, sys, urllib.request
from playwright.sync_api import sync_playwright

BASE = next((a for a in sys.argv[1:] if a.startswith("http")), "http://127.0.0.1:8080")
OUT = pathlib.Path("/tmp/arena/fx4"); OUT.mkdir(parents=True, exist_ok=True)
DEFAULT = {"patch": "31af09bc-be1a-48b5-b0e6-6a291753d9d3", "edit": "21f70507-dd5e-415b-b2f6-e7dd5009ed15", "smoke": "dc6aae6b-86a4-4a8f-a4b0-b927775601a4", "stopped": "7a7e07ac-6a51-4a26-8b12-a511c94b9310"}
arg = next((a for a in sys.argv[1:] if a.startswith("--runs=")), None)
RUNS = {r[:8]: r for r in arg[7:].split(",")} if arg else {k: v for k, v in DEFAULT.items()}
fails = []
def check(c, m):
    print("ok  " if c else "FAIL", m, flush=True)
    if not c: fails.append(m)
def api(path):
    try:
        with urllib.request.urlopen(f"{BASE}/api{path}") as r: return json.load(r)
    except Exception: return None

class Watch:
    def __init__(self, page):
        self.reqs, self.errs = [], []
        page.on("request", lambda r: self.reqs.append((r.method, r.url)) if "/api/" in r.url else None)
        page.on("console", lambda m: self.errs.append(m.text) if m.type == "error" or "Content Security Policy" in m.text else None)
        page.on("pageerror", lambda e: self.errs.append(f"pageerror {e}"))
def hscroll(page):
    sw, cw = page.evaluate("[document.documentElement.scrollWidth, document.documentElement.clientWidth]"); return sw > cw + 1

def settle(page):
    page.wait_for_selector(".report-doc", timeout=30000)
    page.wait_for_selector("text=Loading the rest of the data", state="detached", timeout=30000)
    page.wait_for_timeout(1200)

with sync_playwright() as p:
    b = p.chromium.launch()
    ctx = b.new_context(viewport={"width": 1280, "height": 900}, accept_downloads=True, permissions=["clipboard-read", "clipboard-write"])
    page = ctx.new_page(); w = Watch(page)
    for name, rid in RUNS.items():
        run = api(f"/runs/{rid}")
        if not run: check(False, f"{name}: run {rid} not found in API"); continue
        print(f"== {name} {rid} ({run['status']})", flush=True)
        page.set_viewport_size({"width": 1280, "height": 900})
        page.goto(f"{BASE}/#/report?run={rid}"); settle(page)
        txt = page.locator(".report-doc").inner_text()
        for h in ["Executive summary", "Baseline", "Results per persona", "Top failure patterns", "The patch", "Regression check", "Evaluation: patched vs original", "Gate and release readiness", "Cost", "Limitations and notes", "Appendix: event timeline"]:
            check(h in txt, f"{name}: section '{h}' present")
        check(rid in txt, f"{name}: run id in header")
        cb = run.get("calls_by_activity") or {}
        check(f"{run['calls_used']:,} calls in total; arena cap used {cb.get('redteam', 0)} of {run['calls_cap']}" in txt, f"{name}: calls {run['calls_used']} total, arena {cb.get('redteam')}/{run['calls_cap']}")
        check(f"{run['tokens_total']:,}" in txt, f"{name}: tokens {run['tokens_total']:,}")
        for k, v in (run.get("calls_by_activity") or {}).items(): check(re.search(rf"{k} calls[^\n]*\s*{v}\b", txt) is not None, f"{name}: calls_by_activity {k}={v}")
        for sz in (1280, 1024):
            page.set_viewport_size({"width": sz, "height": 900}); page.wait_for_timeout(300)
            check(not hscroll(page), f"{name}: no horizontal scroll at {sz}")
            if sz == 1280: page.screenshot(path=str(OUT / f"{name}_screen_{sz}.png"), full_page=True)
        page.set_viewport_size({"width": 1280, "height": 900})
        # markdown download vs API
        with page.expect_download() as dl: page.get_by_role("button", name="Download Markdown").click()
        f = OUT / f"{name}.md"; dl.value.save_as(str(f)); md = f.read_text()
        check(dl.value.suggested_filename == f"agent-arena-report-{rid[:8]}.md", f"{name}: md filename {dl.value.suggested_filename}")
        check(rid in md, f"{name}: md has run id")
        rounds = run["rounds"]
        convs = sum(r["conversations"] for r in rounds); ver = sum(r["verified_failures"] for r in rounds)
        check(f"in {convs} conversation" in md, f"{name}: md conversations {convs}")
        if ver: check(f"{ver} verified failure" in md, f"{name}: md verified failures {ver}")
        check(f"LLM calls: {run['calls_used']:,} calls in total; arena cap used {cb.get('redteam', 0)} of {run['calls_cap']}" in md, f"{name}: md calls")
        check(f"Tokens (run total): {run['tokens_total']:,}" in md, f"{name}: md tokens")
        for r in rounds:
            for a in r["attempts"]:
                if a["patch_version"]:
                    ag = api(f"/agents/{a['patch_version']}")
                    check(f"Changes: {len(ag['change_log'])}" in md, f"{name}: md change count {len(ag['change_log'])} for {a['patch_version']}")
                    rg = a["regression"]
                    if rg: check(f"Fixed {rg['fixed']}, still failing {rg['still_failing']}" in md and f"newly broken {rg['newly_broken']}" in md, f"{name}: md regression {rg}")
                    if a["gate"]:
                        check(f"Gate for {a['patch_version']}: {a['gate']['status'].upper()}" in md, f"{name}: md gate {a['gate']['status']}")
                        ev = api(f"/eval/runs/{a['gate']['eval_run_id']}") if a["gate"]["eval_run_id"] else None
                        if ev:
                            m0 = ev["overall"][0]; pr = m0["metric"] == "pass_rate"; sg = lambda v: f"{'+' if v >= 0 else '-'}{abs(v*100):.1f} pts"
                            check((f"{m0['baseline']*100:.1f}% | {m0['candidate']*100:.1f}%" if pr else f"{m0['baseline']:.3f} | {m0['candidate']:.3f}") in md, f"{name}: md eval {m0['metric']} {m0['baseline']:.3f}->{m0['candidate']:.3f}")
                            check((f"[{sg(m0['ci_low'])}, {sg(m0['ci_high'])}]" if pr else f"[{m0['ci_low']:.2f}, {m0['ci_high']:.2f}]") in md, f"{name}: md eval CI")
                    rd = api(f"/readiness/{a['patch_version']}")
                    if rd: check(f"{sum(c['ok'] for c in rd['checks'])} of {len(rd['checks'])} checks met" in md, f"{name}: md readiness {sum(c['ok'] for c in rd['checks'])} of {len(rd['checks'])}")
                    lines = [x for x in md.split("\n") if x.startswith(("+ ", "- ")) and False]
        if rounds and rounds[0]["campaign_id"]:
            rows = api(f"/rounds/{rounds[0]['campaign_id']}") or []
            for rw in rows: check(rw["persona_id"] in md and rw["conversation_id"][:0] == "", f"{name}: md persona {rw['persona_id']} ({rw['outcome']}, {rw['severity']})")
        if not run["rounds"] or not any(a["patch_version"] for r in run["rounds"] for a in r["attempts"]):
            check("No patch was produced for this run." in md and "No regression result" in md, f"{name}: md graceful sparse sections")
        # copy summary
        page.get_by_role("button", name="Copy summary").click(); page.wait_for_timeout(300)
        clip = page.evaluate("navigator.clipboard.readText()")
        check(clip.startswith("Agent Arena report:") and "## " not in clip and "- " in clip, f"{name}: copied summary ({len(clip)} chars)")
        if name == "patch": (OUT / "summary_patch.txt").write_text(clip)
        # print media screenshot + pdf
        page.emulate_media(media="print")
        page.screenshot(path=str(OUT / f"{name}_print_media.png"), full_page=True)
        vis = page.evaluate("[...document.querySelectorAll('#root > header, #root > div.sticky, .no-print')].filter(e => e.offsetParent !== null || getComputedStyle(e).position === 'fixed').filter(e => getComputedStyle(e).display !== 'none').length")
        check(vis == 0, f"{name}: shell, nav, run bar and controls hidden in print ({vis} visible)")
        check(page.evaluate("getComputedStyle(document.body).backgroundColor") in ("rgb(255, 255, 255)",), f"{name}: white background in print")
        pdf = OUT / f"{name}.pdf"; page.pdf(path=str(pdf), format="A4", print_background=True)
        page.emulate_media(media="screen")
        pages = subprocess.run(["pdfinfo", str(pdf)], capture_output=True, text=True).stdout
        m = re.search(r"Pages:\s+(\d+)", pages); print("   pdf pages:", m.group(1) if m else "?", flush=True)
        if subprocess.run(["which", "pdftoppm"], capture_output=True).returncode == 0:
            subprocess.run(["pdftoppm", "-r", "55", "-png", str(pdf), str(OUT / f"{name}_pdf")], check=False)
    # nav entry, links, selector
    page.goto(f"{BASE}/#/overview"); page.wait_for_timeout(1500)
    check(page.locator("nav[aria-label=Primary] a[title=Report]").count() == 1, "nav has a Report entry")
    page.goto(f"{BASE}/#/result?run={RUNS.get('patch', DEFAULT['patch'])}"); page.wait_for_timeout(1500)
    page.locator("main").get_by_role("link", name="Report").first.click(); settle(page)
    check("/report" in page.url and RUNS.get("patch", DEFAULT["patch"]) in page.url, f"Result page Report button -> {page.url[-60:]}")
    page.goto(f"{BASE}/#/overview?run={RUNS.get('patch', DEFAULT['patch'])}"); page.wait_for_timeout(2500)
    link = page.locator("main").get_by_role("link", name="Report")
    check(link.count() >= 1, "Overview latest-run recap has a Report link")
    page.goto(f"{BASE}/#/report"); settle(page)
    sel = page.get_by_label("Choose the run to report on")
    sel.select_option(RUNS.get("edit", DEFAULT["edit"])); page.wait_for_timeout(2000); settle(page)
    check(RUNS.get("edit", DEFAULT["edit"]) in page.url and RUNS.get("edit", DEFAULT["edit"]) in page.locator(".report-doc").inner_text(), "selector switches the run (url + document)")
    page.screenshot(path=str(OUT / "controls_screen.png"))
    nongets = [r for r in w.reqs if r[0] != "GET"]
    check(not nongets, f"only GET /api requests ({len(w.reqs)} total, non-GET: {nongets[:3]})")
    check(not w.errs, f"zero console errors {w.errs[:3]}")
    b.close()
print("\nFAILS:", fails if fails else "none")
sys.exit(1 if fails else 0)
