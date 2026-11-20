"""V-3 shared helpers: whole-session watcher (console error+warning, CSP, pageerror, HTTP>=400 for any url, requestfailed, non-GET POST log)."""
import json, pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).parent))
import v1_lib
from v1_lib import api, hscroll, BASE, API, goto
OUT = pathlib.Path("/tmp/arena/v3"); OUT.mkdir(parents=True, exist_ok=True)

def shot(page, name, full=False):
    p = OUT / f"{name}.png"; page.screenshot(path=str(p), full_page=full); return p

class Watch:
    def __init__(self, page, label=""):
        self.label = label; self.console = []; self.net = []; self.posts = []; self.n_req = 0
        page.on("console", lambda m: self.console.append(f"{m.type}: {m.text}") if m.type in ("error", "warning") or "Content Security Policy" in m.text else None)
        page.on("pageerror", lambda e: self.console.append(f"pageerror: {e}"))
        page.on("request", lambda r: setattr(self, "n_req", self.n_req + 1))
        def resp(r):
            if r.status >= 400: self.net.append(f"HTTP {r.status} {r.request.method} {r.url}")
            if r.request.method != "GET" and "/api/" in r.url: self.posts.append((r.request.method, r.url.replace(BASE, ""), r.status))
        page.on("response", resp)
        page.on("requestfailed", lambda r: self.net.append(f"requestfailed {r.url} {r.failure}") if "stream" not in r.url else None)
    def dump(self, name):
        json.dump({"label": self.label, "console": self.console, "net": self.net, "posts": self.posts, "n_req": self.n_req}, open(OUT / f"watch-{name}.json", "w"), indent=1)
