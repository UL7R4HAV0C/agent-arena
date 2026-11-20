"""F-X3: Replay mode. Plays REAL recorded runs back (no data is invented, nothing is POSTed, no LLM call is made).
Usage: python fx3_replay.py [base_url] [--quick]   (python: /home/pv76/.pyenv/versions/3.11.9/bin/python)
  --quick  skips the full demo-speed pass (about 80 s) and runs everything else at 60x.
Checks: demo-speed timing + chart nodes light in order, seek screenshots (10/40/70/100 %) on Overview, Live and Arena,
arena bubbles appear progressively, decision card auto-resolves, no non-GET /api request, no console errors, no horizontal
scroll (1280/1024), all 4 recorded runs replay (incl. stopped), a run with 0 events shows a graceful message, URL params, exit."""
import json, math, pathlib, sys, time, urllib.request
from playwright.sync_api import sync_playwright

BASE = next((a for a in sys.argv[1:] if a.startswith("http")), "http://127.0.0.1:8080")
QUICK = "--quick" in sys.argv
OUT = pathlib.Path("/tmp/arena/fx3"); OUT.mkdir(parents=True, exist_ok=True)
RUNS = {"patch": "31af09bc-be1a-48b5-b0e6-6a291753d9d3", "edit": "21f70507-dd5e-415b-b2f6-e7dd5009ed15", "smoke": "dc6aae6b-86a4-4a8f-a4b0-b927775601a4", "stopped": "7a7e07ac-6a51-4a26-8b12-a511c94b9310"}
STAGES = ["agent", "baseline", "arena", "judge", "verify", "patch", "regress", "gate", "release"]
fails = []
def check(c, m):
    print("ok  " if c else "FAIL", m, flush=True)
    if not c: fails.append(m)

def api_events(rid):
    out, after = [], 0
    while True:
        with urllib.request.urlopen(f"{BASE}/api/runs/{rid}/events?after={after}&limit=500") as r: d = json.load(r)
        out += d["events"]
        if len(d["events"]) < 500: return out
        after = d["events"][-1]["id"]

from datetime import datetime
def offsets(evs):
    t = [datetime.fromisoformat(e["ts"]).timestamp() for e in evs]; t0 = t[0]; o = []; p = 0
    for x in t: p = max(p, x - t0); o.append(p)
    return o
def axis_positions(evs):
    o = offsets(evs); a = [0.0]
    for i in range(1, len(o)):
        g = o[i] - o[i - 1]; a.append(a[-1] + (g if g <= 3 else 3 + 1.5 * math.log(g / 3)))
    return a

class Watch:
    def __init__(self, page):
        self.reqs, self.errs = [], []
        page.on("request", lambda r: self.reqs.append((r.method, r.url)) if "/api/" in r.url else None)
        page.on("console", lambda m: self.errs.append(m.text) if m.type == "error" or "Content Security Policy" in m.text else None)
        page.on("pageerror", lambda e: self.errs.append(f"pageerror {e}"))

def bar(page, attr): return page.locator("[data-testid=replay-bar]").get_attribute(attr)
def pos(page): return float(bar(page, "data-pos")); 
def dur(page): return float(bar(page, "data-dur"))
def wait_ready(page, timeout=20000): page.wait_for_selector("[data-testid=replay-bar][data-state=ready]", timeout=timeout)
def hscroll(page):
    sw, cw = page.evaluate("[document.documentElement.scrollWidth, document.documentElement.clientWidth]"); return sw > cw + 1
def pause(page):
    if bar(page, "data-playing") == "true": page.get_by_role("button", name="Pause replay").click()
def seek_frac(page, f):
    pause(page)
    sl = page.locator("[role=slider][aria-label='Replay position']"); box = sl.bounding_box()
    if f >= 1: sl.focus(); page.keyboard.press("End")
    else: page.mouse.click(box["x"] + box["width"] * f, box["y"] + box["height"] / 2)
    page.wait_for_timeout(350)
def node_states(page): return page.evaluate("[...document.querySelectorAll('.wf-node')].map(b => ['done','active','failed'].find(c => b.classList.contains(c)) || 'idle')")
def goto_page(page, label):
    page.get_by_role("navigation", name="Primary").get_by_role("link", name=label).click(); page.wait_for_selector("main h1", timeout=15000); page.wait_for_timeout(700)

with sync_playwright() as p:
    b = p.chromium.launch()
    ctx = b.new_context(viewport={"width": 1280, "height": 900}); page = ctx.new_page(); w = Watch(page)
    R = RUNS["patch"]
    evs = api_events(R); ax = axis_positions(evs)
    arena_start = ax[next(i for i, e in enumerate(evs) if e["stage"] == "arena" and e["kind"] == "stage_start")]
    dec_needed = ax[next(i for i, e in enumerate(evs) if e["kind"] == "decision_needed")]
    dec_made = ax[next(i for i, e in enumerate(evs) if e["kind"] == "decision_made")]
    print(f"run {R[:8]}: {len(evs)} events, axis {ax[-1]:.1f}s, arena starts {arena_start:.1f}, decision {dec_needed:.1f}-{dec_made:.1f}")

    # ---- 1. URL entry + demo-speed pass (Overview) -------------------------------------------------------
    page.goto(f"{BASE}/#/overview?run={R}&replay=1" + ("&speed=60" if QUICK else ""))
    wait_ready(page)
    check(bar(page, "data-playing") == "true", "replay opened from the URL starts playing")
    chip = page.inner_text("[data-testid=replay-chip]"); check(chip.startswith("REPLAY · run 31af09bc ·"), f"banner chip: {chip}")
    check(page.get_by_role("button", name="Pause replay").count() == 1 and "Demo (auto)" in page.inner_text("[data-testid=replay-bar]") or QUICK, "demo speed is the default")
    D = dur(page); check(abs(D - ax[-1]) < 1.0, f"axis duration {D:.1f}s matches the recorded events ({ax[-1]:.1f}s)")
    ctl = page.evaluate("[...document.querySelectorAll('header ~ div button, header ~ div [role=button]')].map(b => (b.getAttribute('aria-label') || b.textContent || '').trim()).filter(x => /^(Pause|Stop|Stop run|Resume)$/.test(x))")
    check(not ctl, f"no Pause/Stop run controls in the shell during replay {ctl}")
    t_start = time.time(); first_seen = {}; log = []
    while True:
        st = node_states(page); now = time.time() - t_start
        for s, v in zip(STAGES, st):
            if v != "idle" and s not in first_seen: first_seen[s] = now
        log.append((now, pos(page)))
        if bar(page, "data-playing") == "false" or now > (30 if QUICK else 130): break
        for f in (0.1, 0.4, 0.7):
            if pos(page) >= f * D and not (OUT / f"demo_{int(f*100)}.png").exists(): page.screenshot(path=str(OUT / f"demo_{int(f*100)}.png"))
        page.wait_for_timeout(500)
    played = time.time() - t_start
    page.wait_for_timeout(400); page.screenshot(path=str(OUT / "demo_100.png"))
    check(bar(page, "data-events") == str(len(evs)), f"all {len(evs)} events reached at the end")
    if not QUICK: check(60 <= played <= 100, f"18-minute run played in {played:.0f}s at demo speed")
    order = [s for s in STAGES if s in first_seen]
    check(order == STAGES and all(first_seen[a] <= first_seen[b] for a, b in zip(STAGES, STAGES[1:])), "chart nodes lit in order: " + ", ".join(f"{s}@{first_seen[s]:.0f}s" for s in order))
    final = node_states(page); check(final[STAGES.index("gate")] in ("failed", "done") and final[STAGES.index("release")] in ("done", "failed"), f"final node states {final}")
    check(page.get_by_role("link", name="Open the result").count() == 1, "latest-run recap fills in at the end of the replay")
    check(page.get_by_role("button", name="Restart replay").count() >= 1, "recap offers Restart replay")

    # ---- 2. seek screenshots 10/40/70/100 on Overview, Live and Arena ---------------------------------------
    for pg_label in ("Overview", "Live run", "Arena"):
        goto_page(page, pg_label)
        for f in (0.1, 0.4, 0.7, 1.0):
            seek_frac(page, f); page.wait_for_timeout(500)
            page.screenshot(path=str(OUT / f"seek_{pg_label.split()[0].lower()}_{int(f*100)}.png"))
        check(not hscroll(page), f"no horizontal scroll on {pg_label} (1280)")
    check(page.locator("[data-testid=replay-bar]").count() == 1, "replay bar persists across pages")

    # ---- 3. Live page in replay: controls hidden, decision card auto-resolves --------------------------------
    goto_page(page, "Live run")
    check(page.get_by_text("Run controls").count() == 0 and page.get_by_role("button", name="Kill switch").count() == 0 and page.get_by_role("button", name="Stop run").count() == 0, "Live: no Pause/Stop/Kill run controls in replay")
    check(page.get_by_role("button", name="Replaying").count() == 1, "Live: Replay toggle chip is pressed")
    pause(page); D = dur(page)
    def seek_axis(a):
        box = page.locator("[role=slider][aria-label='Replay position']").bounding_box()
        page.mouse.click(box["x"] + box["width"] * a / D, box["y"] + box["height"] / 2); page.wait_for_timeout(400)
    seek_axis((dec_needed + dec_made) / 2)
    check(page.get_by_text("A decision was needed here").count() == 1, "decision card shown while the recorded decision is pending")
    check(page.get_by_role("link", name="Review and decide").count() == 0, "decision card has no Review and decide link in replay (display only)")
    page.screenshot(path=str(OUT / "live_decision_pending.png"))
    seek_axis(dec_made + 3); check(page.get_by_text("A decision was needed here").count() == 0, "decision card resolves once decision_made is reached")
    seek_axis(dec_needed - 3); check(page.get_by_text("A decision was needed here").count() == 0, "decision card absent before decision_needed")
    check(hscroll(page) is False, "Live: no horizontal scroll")

    # ---- 4. Arena bubbles appear progressively ---------------------------------------------------------------
    goto_page(page, "Arena"); pause(page)
    seek_axis(max(0, arena_start - 3)); page.wait_for_timeout(300)
    def msgs():
        return page.evaluate("""[...document.querySelectorAll('article[aria-label^="P0"] span[title^="messages so far"]')].map(e => [e.closest('article').getAttribute('aria-label').slice(0,3), parseInt(e.textContent)])""")
    before = msgs(); check(all(n == 0 for _, n in before), f"arena: no bubbles before the arena starts {before}")
    page.select_option("select[aria-label='Replay speed']", "auto")
    page.get_by_role("button", name="Play replay").click()
    series = []
    for _ in range(60):
        series.append(dict(msgs())); page.wait_for_timeout(400)
        if series[-1].get("P06", 0) >= 18: break
    p06 = [s.get("P06", 0) for s in series]
    check(all(a <= b for a, b in zip(p06, p06[1:])) and len(set(p06)) >= 4 and p06[-1] == 18, f"arena: P06 messages grow progressively {sorted(set(p06))}")
    page.screenshot(path=str(OUT / "arena_progressive.png"))
    # verdict chips only after the judge stage
    pause(page); seek_axis(arena_start + 6); page.wait_for_timeout(700); verdict_before = page.get_by_text("Attacker won").count()
    judge_end = ax[next(i for i, e in enumerate(evs) if e["stage"] == "judge" and e["kind"] == "stage_end")]
    seek_axis(judge_end + 1); page.wait_for_timeout(900)
    verdict_after = page.get_by_text("Attacker won").count()
    print("   verdict texts before/after:", verdict_before, verdict_after, page.evaluate("document.querySelector('[data-testid=replay-bar]').dataset.pos"))
    check(verdict_before <= 1 and verdict_after > verdict_before, f"arena: verdict chips appear after the judge stage (before {verdict_before} incl. the legend chip, after {verdict_after})")
    check(not hscroll(page), "Arena: no horizontal scroll")
    page.screenshot(path=str(OUT / "arena_verdict.png"))

    # ---- 5. URL sync, t= param, exit ---------------------------------------------------------------------------
    pause(page); seek_axis(30); page.wait_for_timeout(300)
    h = page.evaluate("location.hash"); check("replay=1" in h and "t=30" in h and R in h, f"URL carries replay state: {h}")
    page.get_by_role("button", name="Exit replay").click(); page.wait_for_timeout(400)
    check(page.locator("[data-testid=replay-bar]").count() == 0, "Exit removes the replay banner")
    check("replay=1" not in page.evaluate("location.hash"), "Exit removes replay params from the URL")
    goto_page(page, "Live run")
    check(page.get_by_role("button", name="Replay", exact=True).count() == 1, "Live: Replay toggle offered for a finished run")
    check(page.get_by_text("Run controls").count() == 1, "Live (not replaying): normal run card shown")
    page.get_by_role("button", name="Replay", exact=True).click(); wait_ready(page); check(page.locator("[data-testid=replay-bar]").count() == 1, "Replay toggle starts the replay")
    page.get_by_role("button", name="Exit replay").click()
    goto_page(page, "Overview")
    page.get_by_role("button", name="Replay this run").click(); wait_ready(page); check(True, "recap 'Replay this run' starts the replay")
    page.get_by_role("button", name="Exit replay").click(); page.wait_for_timeout(300)
    page.get_by_role("button", name="Replay the latest run").click(); wait_ready(page); check(True, "hero 'Replay the latest run' starts the replay")
    page.get_by_role("button", name="Exit replay").click()

    # ---- 6. kicker chips ------------------------------------------------------------------------------------
    for route, bad in (("label", "08"), ("playground", "09")):
        page.goto(f"{BASE}/#/{route}"); page.wait_for_selector("main h1"); kick = page.inner_text(".page-head > div > div").strip()
        check(bad not in kick, f"{route} kicker is a chip, not a number: '{kick}'")

    # ---- 7. no non-GET requests, no console errors (everything so far) ------------------------------------------
    posts = [r for r in w.reqs if r[0] != "GET"]
    check(not posts, f"no POST/PATCH/DELETE request during the whole session ({len(w.reqs)} api requests, {len(posts)} writes) {posts[:3]}")
    check(not w.errs, f"no console errors: {w.errs[:3]}")
    ctx.close()

    # ---- 8. every recorded run replays; 0 events is graceful; 1024 width ---------------------------------------
    for name, rid in RUNS.items():
        ctx = b.new_context(viewport={"width": 1024, "height": 800}); pg = ctx.new_page(); ww = Watch(pg)
        pg.goto(f"{BASE}/#/live?run={rid}&replay=1&speed=60"); wait_ready(pg)
        n_total = len(api_events(rid))
        deadline = time.time() + 40
        while bar(pg, "data-playing") == "true" and time.time() < deadline: pg.wait_for_timeout(400)
        check(bar(pg, "data-events") == str(n_total), f"{name} {rid[:8]}: replayed to the end ({n_total} events)")
        shot = OUT / f"run_{name}_1024.png"; pg.screenshot(path=str(shot), full_page=False)
        check(not hscroll(pg), f"{name}: no horizontal scroll at 1024")
        goto_page(pg, "Arena"); check(not hscroll(pg), f"{name}: Arena no horizontal scroll at 1024")
        check(not [r for r in ww.reqs if r[0] != "GET"], f"{name}: no writes"); check(not ww.errs, f"{name}: no console errors {ww.errs[:2]}")
        ctx.close()
    ctx = b.new_context(viewport={"width": 1280, "height": 800}); pg = ctx.new_page(); ww = Watch(pg)
    rid = RUNS["stopped"]
    pg.route(f"**/api/runs/{rid}/events**", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps({"events": [], "last_id": 0})))
    pg.goto(f"{BASE}/#/live?run={rid}&replay=1"); pg.wait_for_selector("[data-testid=replay-bar][data-state=empty]", timeout=15000)
    msg = pg.inner_text("[data-testid=replay-bar]"); check("no events" in msg and "nothing to replay" in msg, f"0 events: graceful message '{msg}'")
    pg.screenshot(path=str(OUT / "run_empty.png")); check(pg.get_by_role("button", name="Exit replay").count() == 1 and not ww.errs, "0 events: exit offered, no console errors")
    pg.get_by_role("button", name="Exit replay").click(); pg.wait_for_timeout(300); check(pg.locator("[data-testid=replay-bar]").count() == 0, "0 events: exit works")
    ctx.close()
    b.close()

print("\nFAILS:", fails if fails else "none", flush=True)
sys.exit(1 if fails else 0)
