"""V-1 (f): prefers-reduced-motion. For every route, list animations that are still running forever (infinite) with and without reduce.
Usage: python v1_motion.py   (best run while a run is live so pulses/chart flow exist)"""
import sys, json
from playwright.sync_api import sync_playwright
sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent))
from v1_lib import *
JS = """() => document.getAnimations().filter(a => { const t = a.effect && a.effect.getTiming(); return t && t.iterations === Infinity && a.playState === 'running'; })
  .map(a => (a.effect.target && (a.effect.target.className && a.effect.target.className.baseVal !== undefined ? a.effect.target.className.baseVal : a.effect.target.className) || a.effect.target.tagName) + ' :: ' + (a.animationName || a.transitionProperty))"""
bad = []
with sync_playwright() as p:
    b = p.chromium.launch()
    for mode in ("no-preference", "reduce"):
        ctx = b.new_context(viewport={"width": 1280, "height": 900}, reduced_motion=mode); pg = ctx.new_page()
        for r in ("overview", "new", "live", "arena", "findings", "decision", "result", "prompts", "settings"):
            goto(pg, r, settle=1800)
            a = pg.evaluate(JS)
            print(mode, r, len(a), sorted(set(a))[:6])
            if mode == "reduce" and a: bad.append((r, sorted(set(a))))
        ctx.close()
    b.close()
print("REDUCED-MOTION VIOLATIONS:", json.dumps(bad, indent=1) if bad else "none")
sys.exit(1 if bad else 0)
