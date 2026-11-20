"""F-H: real recorded runs. c86986a2 (P05 review->review) must never show 'newly broken' as non-zero; 20b29dd6 must show the validator rejection text on Live, Result and Report. Read-only.
Usage: python e2e/fh_real.py [base_url] [out_dir]"""
import sys, re, pathlib
from playwright.sync_api import sync_playwright
BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8080"
OUT = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/fh"); OUT.mkdir(parents=True, exist_ok=True)
A = "c86986a2-5428-4d75-80f1-7afaf498e6d7"; B = "20b29dd6-4073-4d4b-9147-3c81312339e6"; C = "3c56dfd8-7368-4664-bb78-3c5d2d9f48a2"
errs = []; fails = []
def check(name, ok, extra=""):
    print(("ok   " if ok else "FAIL ") + name + (" :: " + extra if extra and not ok else "")); (None if ok else fails.append(name))
with sync_playwright() as p:
    b = p.chromium.launch(); page = b.new_context(viewport={"width": 1400, "height": 1000}).new_page()
    page.on("console", lambda m: errs.append(m.text) if m.type == "error" else None); page.on("pageerror", lambda e: errs.append(str(e)))
    def txt(route, rid, wait=3500):
        page.goto(f"{BASE}/#/{route}?run={rid}"); page.reload(); page.wait_for_selector("main h1"); page.wait_for_timeout(wait); return page.inner_text("main")
    t = txt("result", A); page.screenshot(path=str(OUT / "A-result.png"), full_page=True)
    check("A result: no non-zero 'newly broken'", not re.search(r"newly broken [1-9]", t), re.findall(r".{30}newly broken.{10}", t)[0:2].__str__())
    check("A result: shows 'not comparable' or 'needs review'", bool(re.search(r"not comparable|needs review", t)))
    t = txt("report", A); page.screenshot(path=str(OUT / "A-report.png"), full_page=True)
    check("A report: no '1 newly broken'", not re.search(r"[1-9] newly broken", t) and not re.search(r"newly broken [1-9]", t), re.findall(r".{40}newly broken.{10}", t).__str__())
    check("A report: summary says needing review/not comparable", bool(re.search(r"needing review|not comparable|needs review", t)))
    for rid, nm in ((B, "B"), (C, "C")):
        t = txt("result", rid); page.screenshot(path=str(OUT / f"{nm}-result.png"), full_page=True)
        check(f"{nm} result: validator rejection text", bool(re.search(r"the patch proposal was rejected by the safety validator", t)), t[:300])
        t = txt("report", rid); page.screenshot(path=str(OUT / f"{nm}-report.png"), full_page=True)
        check(f"{nm} report: validator rejection text", bool(re.search(r"the patch proposal was rejected by the safety validator", t)))
        t = txt("live", rid); page.screenshot(path=str(OUT / f"{nm}-live.png"), full_page=True)
        check(f"{nm} live: rejected shown", bool(re.search(r"rejected by the safety validator", t)), t[:200])
    check("no console errors", not errs, str(errs))
    b.close()
print("FAILS:", fails or "none")
