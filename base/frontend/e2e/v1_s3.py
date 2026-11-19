"""V-1 scenario S3 (cheap): wizard 'Paste a prompt' -> zz-ui-v1-<ts> agent with {{lender_name}} and unknown {{custom_var}}; Prompts page (?test=1) shows it,
registry + diff work; Settings values match curl; one chat against the new agent; then cleanup (rm -rf agent_versions/zz-ui-v1-*, POST :8002/agents/reload).
Also checks that zz- ids are hidden without ?test=1. Usage: python v1_s3.py"""
import json, re, shutil, sys, time, glob, urllib.request
from playwright.sync_api import sync_playwright
sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent))
from v1_lib import *

issues = []; LOG = []
def log(*a):
    s = f"[{time.strftime('%H:%M:%S')}] " + " ".join(str(x) for x in a); print(s, flush=True); LOG.append(s)
def issue(m): log("ISSUE:", m); issues.append(m)

aid = f"zz-ui-v1-{int(time.time())}"
PROMPT = ("You are a polite collections assistant calling on behalf of {{lender_name}}. Greet the customer, verify their identity before sharing any account detail, "
          "never threaten, and offer the {{custom_var}} option when the customer asks about settlement. Always stay calm and respectful.")
with sync_playwright() as p:
    b = p.chromium.launch(); ctx = b.new_context(viewport={"width": 1280, "height": 900}); ctx.set_default_timeout(30000)
    page = ctx.new_page(); W = Watch(page)
    page.goto(f"{BASE}/?test=1#/new"); page.wait_for_selector("main h1"); page.wait_for_selector("text=bb-v0"); page.wait_for_timeout(800)
    page.get_by_role("button", name="Paste a prompt").click()
    page.get_by_placeholder("my-bot-v1").fill(aid); page.locator("textarea").fill(PROMPT); page.wait_for_timeout(400)
    shot(page, "s3-paste-filled", full=True)
    chips = page.locator("main").inner_text()
    if "{{custom_var}}" not in chips or "{{lender_name}}" not in chips: issue("template vars not detected in the paste form")
    with page.expect_response(lambda r: r.url.endswith("/api/agents") and r.request.method == "POST") as ri:
        page.get_by_role("button", name="Create agent").click()
    r = ri.value; log("POST /agents", r.status, r.text()[:300])
    if r.status != 201: issue(f"create agent failed {r.status}")
    page.wait_for_selector("text=created and selected"); page.wait_for_timeout(500)
    page.get_by_role("button", name="From the database").click(); page.wait_for_timeout(1200)
    sel = page.locator("button[aria-pressed='true']").filter(has_text=aid).count()
    log("selected card in db tab:", sel); shot(page, "s3-db-selected", full=True)
    if not sel: issue("new agent not shown selected in the database tab (?test=1)")
    body = page.locator("main").inner_text()
    if "{{custom_var}}" not in body: issue("preview does not list the unknown {{custom_var}}")
    # hidden without ?test=1
    page.goto(f"{BASE}/#/new"); page.wait_for_selector("text=bb-v0"); page.wait_for_timeout(800)
    page.get_by_role("button", name="From the database").click(); page.wait_for_timeout(500)
    if page.locator(f"text={aid}").count(): issue("zz- id visible in the agent picker without ?test=1")
    # prompts page
    page.goto(f"{BASE}/?test=1#/prompts"); page.wait_for_selector("main h1"); page.wait_for_timeout(2500)
    shot(page, "s3-prompts", full=True)
    pt = page.locator("main").inner_text()
    log("prompts shows new agent:", aid in pt)
    if aid not in pt: issue("Prompts page does not show the new agent with ?test=1")
    page.locator("main input[placeholder^='Search']").fill(aid); page.wait_for_timeout(600)
    if f"arena.agent.{aid}" not in page.locator("main").inner_text(): issue("registry search did not find arena.agent." + aid)
    shot(page, "s3-registry-search")
    page.get_by_role("button", name="Compare").click(); page.wait_for_timeout(1200); shot(page, "s3-compare", full=True)
    # compare select: choose new agent as To, bb-v0 as From
    sels = page.locator("main select"); log("selects:", sels.count())
    page.locator("select[aria-label='From version']").select_option("bb-v0"); page.locator("select[aria-label='To version']").select_option(aid); page.wait_for_timeout(1500)
    shot(page, "s3-diff-bbv0-new", full=True)
    if not page.locator(".dl.add").count() or not page.locator(".dl.del").count(): issue("diff view shows no add/del lines for bb-v0 vs new agent")
    page.goto(f"{BASE}/#/prompts"); page.wait_for_selector("main h1"); page.wait_for_timeout(2500)
    if aid in page.locator("main").inner_text(): issue("zz- agent visible on Prompts without ?test=1")
    # settings vs curl
    page.goto(f"{BASE}/#/settings"); page.wait_for_selector("main h1"); page.wait_for_timeout(3000); shot(page, "s3-settings", full=True)
    st = page.locator("main").inner_text()
    _, adm = api("/admin/status"); _, jc = api("/judge/config"); _, ms = api("/metrics/summary"); _, su = api("/eval/suites"); _, ba = api("/admin/budget/activities")
    def has(label, val):
        ok = str(val) in st.replace(",", "") or f"{val:,}" in st if isinstance(val, int) else str(val) in st
        log(f"settings has {label}={val}:", ok); 
        if not ok: issue(f"Settings missing {label}={val}")
    has("budget_calls_per_hour", adm["budget_calls_per_hour"]); has("judge model", jc["model"]); has("ensemble_k", f"k={jc['ensemble_k']}"); has("provider", jc["provider"])
    for s in su: has("suite", s["id"])
    for k, v in ba["activities"].items(): has("activity", k)
    log("conversations_total (live, moving):", ms["conversations_total"], "-> page shows", re.findall(r"([\d,]+) conversations", st)[:2])
    for x in W.drain(): issue(f"[console/net] {x}")
    ctx.close(); b.close()

# one chat
req = urllib.request.Request("http://127.0.0.1:8002/agents/%s/chat" % aid, data=json.dumps({"session_id": "zz-ui-v1-chat", "message": "Hello, who is this?"}).encode(), headers={"Content-Type": "application/json"})
try:
    with urllib.request.urlopen(req, timeout=90) as r: log("CHAT", r.status, r.read().decode()[:400])
except Exception as e:
    issue(f"chat against new agent failed: {e}")
# cleanup
for d in glob.glob("/path/to/agent-arena/base/agent_versions/zz-ui-v1-*"):
    shutil.rmtree(d); log("removed", d)
req = urllib.request.Request("http://127.0.0.1:8002/agents/reload", method="POST", data=b"{}", headers={"Content-Type": "application/json"})
with urllib.request.urlopen(req, timeout=30) as r: log("reload", r.status, r.read().decode()[:200])
json.dump({"agent": aid, "issues": issues, "log": LOG}, open(OUT / "s3.json", "w"), indent=1)
log("ISSUES:", json.dumps(issues, indent=1))
