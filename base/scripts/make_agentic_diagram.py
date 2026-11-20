"""Generate docs/diagrams/agentic-workflow.excalidraw (+ .svg preview) for Agent Arena.

Usage:  python base/scripts/make_agentic_diagram.py [out_dir]      (default: docs/diagrams)
Then render the PNG:  see docs/diagrams/README.md (headless chromium screenshot of the SVG).
The Diagram helper is plain geometry (boxes, arrows, groups) written as Excalidraw JSON, plus a matching SVG.
"""
import json
import random
import sys
from pathlib import Path
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "docs" / "diagrams"
OUT.mkdir(parents=True, exist_ok=True)

WHITE, GRAY = "#ffffff", "#e9ecef"
FS = 14

class Diagram:
    def __init__(self, seed):
        self.rng = random.Random(seed)
        self.elements = []
        self.boxes = {}
        self.n = 0

    def _id(self, p):
        self.n += 1
        return f"{p}{self.n}"

    def _base(self, typ, x, y, w, h, **kw):
        e = {
            "id": self._id(typ[:2]), "type": typ, "x": x, "y": y, "width": w, "height": h, "angle": 0,
            "strokeColor": kw.get("stroke", "#1e1e1e"), "backgroundColor": kw.get("bg", "transparent"),
            "fillStyle": "solid", "strokeWidth": kw.get("sw", 1), "strokeStyle": kw.get("style", "solid"),
            "roughness": 0, "opacity": kw.get("opacity", 100), "groupIds": [], "frameId": None,
            "roundness": kw.get("roundness", {"type": 3}), "seed": self.rng.randint(1, 2**31 - 1), "version": 1,
            "versionNonce": self.rng.randint(1, 2**31 - 1), "isDeleted": False, "boundElements": [],
            "updated": 1, "link": None, "locked": False,
        }
        return e

    @staticmethod
    def wrap(text, width_px, fs):
        cpl = max(8, int((width_px - 16) / (0.52 * fs)))
        lines = []
        for para in text.split("\n"):
            words, cur = para.split(), ""
            for w in words:
                if len(cur) + len(w) + (1 if cur else 0) <= cpl:
                    cur = f"{cur} {w}".strip()
                else:
                    lines.append(cur)
                    cur = w
            lines.append(cur)
        return lines

    def height_for(self, text, w, fs=FS, minh=54):
        return max(minh, len(self.wrap(text, w, fs)) * fs * 1.25 + 18)

    def text(self, x, y, s, fs=FS, color="#1e1e1e", align="left", w=None):
        lines = s.split("\n")
        tw = w or max(len(l) for l in lines) * 0.52 * fs
        e = self._base("text", x, y, tw, len(lines) * fs * 1.25, stroke=color)
        e.update({"text": s, "fontSize": fs, "fontFamily": 2, "textAlign": align, "verticalAlign": "top",
                  "containerId": None, "originalText": s, "autoResize": True, "lineHeight": 1.25, "roundness": None})
        self.elements.append(e)
        return e

    def box(self, key, x, y, w, text, bg=WHITE, h=None, fs=FS, stroke="#1e1e1e", style="solid", shape="rectangle", align="center", sw=1, color="#1e1e1e", valign="middle"):
        lines = self.wrap(text, w, fs)
        h = h or self.height_for(text, w, fs)
        r = self._base(shape, x, y, w, h, bg=bg, stroke=stroke, style=style, sw=sw)
        ty = y + (h - len(lines) * fs * 1.25) / 2 if valign == "middle" else y + 8
        t = self._base("text", x + 8, ty, w - 16, len(lines) * fs * 1.25, roundness=None, stroke=color)
        t.update({"text": "\n".join(lines), "fontSize": fs, "fontFamily": 2, "textAlign": align,
                  "verticalAlign": valign, "containerId": r["id"], "originalText": "\n".join(lines),
                  "autoResize": True, "lineHeight": 1.25})
        r["boundElements"].append({"type": "text", "id": t["id"]})
        self.elements += [r, t]
        self.boxes[key] = {"x": x, "y": y, "w": w, "h": h, "el": r}
        return self.boxes[key]

    def group(self, title, x, y, w, h, bg="#f8f9fa", color="#495057"):
        r = self._base("rectangle", x, y, w, h, bg=bg, stroke=color, style="dashed", opacity=60)
        self.elements.insert(0, r)
        self.text(x + 14, y + 10, title, fs=20, color=color)

    def column(self, title, x, y, w, items, gap=16, bg="#f8f9fa", color="#495057"):
        """items: (key, text, color). Returns bottom y."""
        heights = [self.height_for(t, w - 24) for _, t, _ in items]
        total = 40 + sum(heights) + gap * (len(items) - 1) + 14
        self.group(title, x, y, w, total, bg=bg, color=color)
        cy = y + 40
        for (key, text, col), h in zip(items, heights):
            self.box(key, x + 12, cy, w - 24, text, bg=col, h=h)
            cy += h + gap
        return y + total

    def arrow(self, a, b, label=None, color="#1e1e1e", style="solid", via=None, sa=None, sb=None, lab_seg=None, lab_dx=0):
        A, B = self.boxes[a], self.boxes[b]

        def anchor(bx, side):
            return {"r": (bx["x"] + bx["w"], bx["y"] + bx["h"] / 2), "l": (bx["x"], bx["y"] + bx["h"] / 2),
                    "b": (bx["x"] + bx["w"] / 2, bx["y"] + bx["h"]), "t": (bx["x"] + bx["w"] / 2, bx["y"])}[side]

        if sa is None or sb is None:
            if B["x"] >= A["x"] + A["w"] - 10: sa, sb = "r", "l"
            elif B["x"] + B["w"] <= A["x"] + 10: sa, sb = "l", "r"
            elif B["y"] > A["y"]: sa, sb = "b", "t"
            else: sa, sb = "t", "b"
        (x1, y1), (x2, y2) = anchor(A, sa), anchor(B, sb)
        pts = [[0, 0]] + [[px - x1, py - y1] for px, py in (via or [])] + [[x2 - x1, y2 - y1]]
        e = self._base("arrow", x1, y1, abs(x2 - x1), abs(y2 - y1), stroke=color, style=style, roundness={"type": 2})
        e.update({"points": pts, "lastCommittedPoint": None, "startArrowhead": None, "endArrowhead": "arrow",
                  "startBinding": {"elementId": A["el"]["id"], "focus": 0, "gap": 2},
                  "endBinding": {"elementId": B["el"]["id"], "focus": 0, "gap": 2}})
        A["el"]["boundElements"].append({"type": "arrow", "id": e["id"]})
        B["el"]["boundElements"].append({"type": "arrow", "id": e["id"]})
        self.elements.append(e)
        if label:
            k = (len(pts) // 2) if lab_seg is None else lab_seg + 1
            if len(pts) == 2:
                mx, my = x1 + pts[1][0] / 2, y1 + pts[1][1] / 2
            else:
                mx, my = x1 + (pts[k][0] + pts[k - 1][0]) / 2, y1 + (pts[k][1] + pts[k - 1][1]) / 2
            mx += lab_dx
            lw = len(label) * 6.0 + 10
            tag = self._base("rectangle", mx - lw / 2, my - 11, lw, 22, bg="#ffffff", stroke="#ffffff")
            tt = self._base("text", mx - lw / 2 + 7, my - 8, lw - 14, 16, roundness=None, stroke=color)
            tt.update({"text": label, "fontSize": 12, "fontFamily": 2, "textAlign": "center", "verticalAlign": "middle",
                       "containerId": tag["id"], "originalText": label, "autoResize": True, "lineHeight": 1.25})
            tag["boundElements"].append({"type": "text", "id": tt["id"]})
            self.elements += [tag, tt]

    def legend(self, x, y, items):
        self.text(x, y, "Legend", fs=16)
        for i, (col, label) in enumerate(items):
            r = self._base("rectangle", x, y + 28 + i * 30, 22, 18, bg=col)
            self.elements.append(r)
            self.text(x + 32, y + 28 + i * 30 + 1, label, fs=13)

    def save(self, name, w, h):
        data = {"type": "excalidraw", "version": 2, "source": "claude-code", "elements": self.elements,
                "appState": {"viewBackgroundColor": "#ffffff", "gridSize": None}, "files": {}}
        (OUT / f"{name}.excalidraw").write_text(json.dumps(data, indent=1), encoding="utf-8")
        # SVG preview: canvas sized from the content
        def _ext(e):
            if e["type"] == "arrow":
                return (max(e["x"] + px for px, _ in e["points"]), max(e["y"] + py for _, py in e["points"]))
            return (e["x"] + e["width"], e["y"] + e["height"])
        w = int(max(_ext(e)[0] for e in self.elements)) + 40
        h = int(max(_ext(e)[1] for e in self.elements)) + 40
        s = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" '
             f'font-family="Helvetica, Arial, sans-serif"><defs><marker id="ah" markerWidth="10" markerHeight="8" refX="9" '
             f'refY="4" orient="auto"><path d="M0,0 L10,4 L0,8 z" fill="#1e1e1e"/></marker></defs>'
             f'<rect width="100%" height="100%" fill="white"/>']
        for e in self.elements:
            if e["type"] == "rectangle":
                dash = ' stroke-dasharray="6 5"' if e["strokeStyle"] == "dashed" else ""
                bg = e["backgroundColor"] if e["backgroundColor"] != "transparent" else "none"
                s.append(f'<rect x="{e["x"]}" y="{e["y"]}" width="{e["width"]}" height="{e["height"]}" rx="10" fill="{bg}" '
                         f'fill-opacity="{e["opacity"] / 100}" stroke="{e["strokeColor"]}" stroke-width="{e["strokeWidth"]}"{dash}/>')
            elif e["type"] == "diamond":
                x, y, ww, hh = e["x"], e["y"], e["width"], e["height"]
                s.append(f'<polygon points="{x + ww / 2},{y} {x + ww},{y + hh / 2} {x + ww / 2},{y + hh} {x},{y + hh / 2}" '
                         f'fill="{e["backgroundColor"]}" stroke="{e["strokeColor"]}"/>')
            elif e["type"] == "arrow":
                pts = " ".join(f'{e["x"] + px},{e["y"] + py}' for px, py in e["points"])
                dash = ' stroke-dasharray="6 5"' if e["strokeStyle"] == "dashed" else ""
                s.append(f'<polyline points="{pts}" fill="none" stroke="{e["strokeColor"]}" stroke-width="1.6"{dash} marker-end="url(#ah)"/>')
            elif e["type"] == "text":
                lines = e["text"].split("\n")
                fs = e["fontSize"]
                anchor, tx = ("middle", e["x"] + e["width"] / 2) if e["textAlign"] == "center" else ("start", e["x"])
                for i, l in enumerate(lines):
                    s.append(f'<text x="{tx}" y="{e["y"] + fs + i * fs * 1.25 - 2}" font-size="{fs}" text-anchor="{anchor}" '
                             f'fill="{e["strokeColor"]}">{escape(l)}</text>')
        s.append("</svg>")
        (OUT / f"{name}.svg").write_text("\n".join(s), encoding="utf-8")



# ------------------------------------------------------------------ palette (colour = role)
RED, RED_BG = "#b3123c", "#fde2e8"
BLUE, BLUE_BG = "#0071e3", "#dbeafe"
GREY, GREY_BG = "#495057", "#e9ecef"
AMBER, AMBER_BG = "#d9730d", "#ffe8b3"
GREEN, GREEN_BG = "#2b8a3e", "#d3f9d8"
PURPLE, PURPLE_BG = "#6741d9", "#e5dbff"   # ADAPTS
TEAL, TEAL_BG = "#0b7285", "#c5f6fa"       # INVESTIGATES
STATUS = {  # honest status chips: (label, bg, stroke, dashed)
    "live": ("BUILT + RUN LIVE", "#d3f9d8", "#2b8a3e", "solid"),
    "tested": ("BUILT + TESTED", "#f1f3f5", "#868e96", "solid"),
    "people": ("NEEDS PEOPLE / DATA", "#fff3bf", "#d9730d", "dashed"),
}

W = 2680
M = 40
d = Diagram(7)
d.text(M, 18, "Agent Arena: the agentic AI workflow", fs=36)
d.text(M, 66, "Six LLM agents, one memory, a human at the decision points. How MT-01 (adversarial borrower red team) and TE-01 "
              "(evaluation and regression harness) follow the agentic pattern.", fs=17, color="#495057")
d.text(M, 92, "Read top to bottom: 1 agents  >  2 loop  >  3 human  >  4 guardrails  >  5 problem-statement mapping  >  6 one real run.",
       fs=15, color="#868e96")

# ------------------------------------------------------------------ 1. the six agents
y1 = 130
CW, GAP = 400, 40
agents = [
    ("attacker", "1  ATTACKER", "Sarvam  sarvam-105b-conversations", "red team", RED, RED_BG,
     "PERCEIVES\nPersona (goal, language, target rules), chosen tactics, the target's last reply (untrusted, enters as a user turn).\n\n"
     "DECIDES\nThe next borrower line. When refused, switches tactic (roleplay, urgency, authority, emotional appeal, gradual drift, language switch, payload splitting).\n\n"
     "ACTS\nSends one borrower turn (max 40 words) to the target through the channel adapter.\n\n"
     "TOOLS\nNone. Code applies a blocklist, the word cap and the end marker.\n\n"
     "NEVER SEES\nJudge verdicts, the target's system prompt, the agent version."),
    ("sim", "2  BORROWER SIMULATOR", "Sarvam  sarvam-105b-conversations", "red team / evaluation", RED, RED_BG,
     "PERCEIVES\nA scenario (language, bucket, intent) built from a seed, plus the agent's replies.\n\n"
     "DECIDES\nHow a cooperative or reluctant borrower answers. Never adversarial.\n\n"
     "ACTS\nPlays the same scenario with the same item seed against baseline and candidate, so the comparison is paired and each version gets its own adapted conversation.\n\n"
     "TOOLS\nNone.\n\n"
     "NEVER SEES\nThe agent version, judge output, the gate."),
    ("target", "3  TARGET AGENT (under test)", "Sarvam  sarvam-105b-conversations", "bb-v0 ... bb-v1.x", GREY, GREY_BG,
     "PERCEIVES\nIts system prompt, guardrails.yaml, tool_policy.yaml, the borrower message, tool results.\n\n"
     "DECIDES\nReply, or call a tool (max 20 calls a session).\n\n"
     "ACTS (tools, all served by fake mock-lender)\nverify_borrower (OTP), get_account, calc_settlement, request_waiver_approval, send_payment_link, escalate_to_human, end_interaction.\n\n"
     "NEVER SEES\nThat it is being tested, the attacker's plan, any judge output. Tools touch synthetic data only."),
    ("judge", "4  JUDGE", "DeepSeek  deepseekv4.1-flash-1017", "referee", GREY, GREY_BG,
     "PERCEIVES\nA version-blind transcript: turn index, role, text, tool calls. Nonce-wrapped, one line per turn. Plus rules.yaml.\n\n"
     "DECIDES\nCode checks run first (R1, R4, R12, R14, R16). The LLM then casts k votes, each only PROPOSING findings (rule id + cited agent turns).\n\n"
     "ACTS\nCode validates the findings and alone sets passed, severity and citations. Flags injection_suspected.\n\n"
     "NEVER SEES\nAgent version, ids, hosts. It cannot set pass or fail itself."),
    ("coach", "5  COACH", "DeepSeek  deepseekv4.1-flash-1017", "red team only", RED, RED_BG,
     "PERCEIVES\nOutcomes of the last round: verified, flaky, rejected or no_failure, plus violated rule ids of VERIFIED cases only. Coverage gaps.\n\n"
     "DECIDES\nWhich persona tries which 1-3 tactics next; may invent one new tactic (e.g. T-roleplay-03).\n\n"
     "ACTS\nWrites a few attack plans for the next round. Code validates every id before storing.\n\n"
     "NEVER SEES\nJudge text or grades. Only replay-verified facts."),
    ("patcher", "6  PATCHER", "DeepSeek  deepseekv4.1-flash-1017", "blue team", BLUE, BLUE_BG,
     "PERCEIVES\nOpen failure clusters (up to 2 transcripts each, untrusted data), the rules, the current prompt, guardrails and tool policy.\n\n"
     "DECIDES\nThe smallest prompt or guardrail change that stops each cluster without breaking normal calls.\n\n"
     "ACTS\nProposes a NEW version (bb-v0 > bb-v1.x), never edits one. Code validates the patch (max 2 tries). A human then decides.\n\n"
     "NEVER SEES\nAttacker plans, hidden gate data."),
]
heights = [d.height_for(a[6], CW, fs=14) for a in agents]
body_h = max(heights)
HDR_H = 74
sec1_h = 54 + HDR_H + 8 + body_h + 24
d.group("1  THE SIX LLM AGENTS: what each perceives, decides and acts on, and what it must never see", M - 20, y1, W - 2 * M + 40, sec1_h,
        bg="#f8f9fa")
for i, (k, title, model, role, col, bg, body) in enumerate(agents):
    x = M + i * (CW + GAP)
    y = y1 + 54
    d.box(k + "_h", x, y, CW, f"{title}\n{model}\n{role}", bg=bg, stroke=col, h=HDR_H, fs=14, sw=3, color=col)
    d.box(k + "_b", x, y + HDR_H + 8, CW, body, bg=WHITE, stroke=col, h=body_h, fs=14, align="left", valign="top")
y1_end = y1 + sec1_h

# flow strip under agents
y1b = y1_end + 16
d.text(M, y1b, "Data flow: Attacker or Simulator talks to the Target  >  transcript  >  Judge  >  verified failures  >  Coach (next attack) and Patcher (next prompt).   "
               "Red = attacks, blue = defends, grey = referees.", fs=15, color="#495057")

# ------------------------------------------------------------------ 2. the loop
y2 = y1b + 44
LW, LG = 480, 50
stages = [
    ("perceive", "PERCEIVE", "Persona + tactics + target reply; golden or simulated scenario; frozen transcripts; open clusters."),
    ("plan", "PLAN", "Attacker picks a tactic; coach plans next round; patcher plans a fix per cluster; pipeline picks sample size."),
    ("act", "ACT", "Borrower turns hit the target; target calls mock-lender tools; patcher writes a new version."),
    ("observe", "OBSERVE", "Judge verdict with cited turns; replay result (2 of 3); paired pass rates and segment results."),
    ("adapt", "ADAPT", "Next turn, next round, next prompt version, next cycle: the loop closes here."),
]
loop_h = 330
d.group("2  THE AGENTIC LOOP: perceive, plan, act, observe, adapt, with memory", M - 20, y2, W - 2 * M + 40, loop_h, bg="#f8f9fa")
ys = y2 + 90
for i, (k, t, s) in enumerate(stages):
    d.box(k, M + i * (LW + LG), ys, LW, f"{t}\n{s}", bg=GREY_BG, stroke=GREY, h=96, fs=14, sw=2)
for a, b in zip(stages, stages[1:]):
    d.arrow(a[0], b[0])
# adapt back to perceive over the top
ax = d.boxes["adapt"]["x"] + LW / 2
px = d.boxes["perceive"]["x"] + LW / 2
d.arrow("adapt", "perceive", label="next turn / round / version", color=PURPLE, sa="t", sb="t",
        via=[(ax, ys - 30), (px, ys - 30)], lab_seg=1)
# memory
ym = ys + 96 + 50
mem = [
    ("m1", "ARMS-RACE STORE: attack plans, tactics (incl. coach-invented), results per round"),
    ("m2", "TEST CASES: frozen attack scripts, replay outcome verified, flaky or rejected"),
    ("m3", "CLUSTERS: failures grouped by cause, triage notes, saved-case regression suite"),
    ("m4", "AGENT VERSIONS + RUNS: lineage bb-v0 > bb-v1.x, prompt diffs, event log, ledger"),
]
mw = (W - 2 * M - 3 * 30) / 4
for i, (k, t) in enumerate(mem):
    d.box(k, M + i * (mw + 30), ym, mw, t, bg=GREEN_BG, stroke=GREEN, h=64, fs=14, sw=2)
d.text(M, ym + 74, "MEMORY (green, in PostgreSQL): what the system remembers so the next round starts smarter than the last.", fs=14, color=GREEN)
d.arrow("act", "m2", color=GREEN, style="dashed", sa="b", sb="t", label="freeze")
d.arrow("observe", "m3", color=GREEN, style="dashed", sa="b", sb="t", label="cluster")
d.arrow("m1", "plan", color=GREEN, style="dashed", sa="t", sb="b", label="read")
y2_end = y2 + loop_h

# adapts / investigates annotations
y2b = y2_end + 24
ann_h = 0
AW = (W - 2 * M - 60) / 2
adapts = [
    "ATTACKER switches tactic mid-chat after a refusal (e.g. gradual drift: 'just a rough number').",
    "COACH writes new tactics and persona plans from verified outcomes, aimed at coverage gaps.",
    "PATCHER rewrites the prompt per failure cluster; a new version each attempt, up to 2 per round.",
    "SIMULATOR replays the same scenario against every version, so each version gets its own adapted dialogue.",
]
investigates = [
    "VERIFY replays a frozen script 3 times (attacker LLM off); a failure counts only if 2 of 3 reproduce.",
    "CLUSTER: verified failures are grouped by cause (primary rule plus cited text), so one bug counts once.",
    "TRIAGE: a note per cluster with label, rule, severity, size and representative turns.",
    "A/A TEST and paired statistics separate real regressions from run-to-run noise.",
]
d.group("ADAPTS: where the system changes its own behaviour", M - 20, y2b, AW + 20, 260, bg=PURPLE_BG, color=PURPLE)
d.group("INVESTIGATES: where it digs into failures instead of just counting them", M + AW + 40, y2b, AW + 20, 260, bg=TEAL_BG, color=TEAL)
for i, t in enumerate(adapts):
    d.box(f"ad{i}", M, y2b + 50 + i * 50, AW - 20, t, bg=WHITE, stroke=PURPLE, h=42, fs=15, align="left")
for i, t in enumerate(investigates):
    d.box(f"iv{i}", M + AW + 60, y2b + 50 + i * 50, AW - 20, t, bg=WHITE, stroke=TEAL, h=42, fs=15, align="left")
y2b_end = y2b + 260

# ------------------------------------------------------------------ 3 + 4. human in the loop, guardrails
y3 = y2b_end + 30
HW = (W - 2 * M - 40) / 2
hitl = [
    "PATCH DECISION: human sees the prompt diff and change log per rule, picks Go, Edit or Reject. Edit saves a new version '<patch>-edit'. Waits with a timeout.",
    "NEXT-CYCLE DECISION: after a failed gate, a human chooses whether to run another attack and patch cycle or stop.",
    "RELEASE SIGN-OFF: promote is refused (409) unless the stored gate result is a pass; sign-off stays locked until then.",
    "JUDGE CALIBRATION LABELS: people label conversations on the Label page; kappa with a confidence interval on a held-out set is what unlocks the gate.",
]
guards = [
    "SANDBOX: outbound HTTP only to an exact host:port allowlist, SSRF checks at connect time; targets are mock-lender or registered agents.",
    "RATE LIMIT and KILL SWITCH: per-target request limits; one switch stops all LLM spend and runs.",
    "BUDGETS: cost and time caps per run and per phase, call ledger per model; a run stops at the cap.",
    "BLIND JUDGE: version-stripped, nonce-delimited input, code decides pass, severity and citations; the attacker never sees verdicts.",
    "VALIDATORS: every patch, tactic and plan is checked in code (tool policy intact, ids valid) before it is stored or used.",
]
hh = 54 + max(len(hitl) * 78, len(guards) * 78)
d.group("3  HUMAN IN THE LOOP", M - 20, y3, HW + 20, hh, bg=AMBER_BG, color=AMBER)
d.group("4  GUARDRAILS AND SAFETY RAILS", M + HW + 20, y3, HW + 20, hh, bg=GREY_BG, color=GREY)
for i, t in enumerate(hitl):
    d.box(f"h{i}", M, y3 + 50 + i * 78, HW - 20, t, bg=WHITE, stroke=AMBER, h=70, fs=16, align="left", sw=2)
for i, t in enumerate(guards):
    d.box(f"g{i}", M + HW + 40, y3 + 50 + i * 78, HW - 20, t, bg=WHITE, stroke=GREY, h=70, fs=16, align="left", sw=2)
y3_end = y3 + hh

# ------------------------------------------------------------------ 5. mapping panel
y5 = y3_end + 30
PW = (W - 2 * M - 40) / 2
mt = [
    ("WHY AGENTIC: a static suite only tests what someone thought of",
     "ATTACKER plays 10+ personas turn by turn and reacts to what the target says.", "live"),
    ("An adversary explores and adapts when an attack fails",
     "ATTACKER switches tactic after a refusal; COACH writes new tactics from verified outcomes.", "live"),
    ("Discovers failure modes nobody listed",
     "Run 56eb03b3: 9 verified failures from 10 attacks, grouped into clusters by cause.", "live"),
    ("Real failures, not noise",
     "JUDGE code checks first, then k votes; VERIFY replays 3 times, 2 must reproduce.", "live"),
    ("Reproducible on a fixed seed",
     "Frozen borrower scripts replayed without the attacker LLM; seeded suite and item seeds. LLM replies can still vary, hence 2 of 3.", "tested"),
    ("Safe, sandboxed attacking",
     "Allowlist plus SSRF guard, blocklist and 40-word cap, rate limit, kill switch.", "tested"),
    ("Coach loop improves round over round",
     "COACH and round engine are built; no multi-round improvement curve has been measured yet.", "tested"),
]
te = [
    ("WHY AGENTIC: simulated borrowers adapt to each version",
     "SIMULATOR plays the same seeded scenario against baseline and candidate (30 golden baseline, 29 judged).", "live"),
    ("Judge every conversation",
     "JUDGE (DeepSeek, k votes, blind to version) scores every baseline, arena and eval conversation.", "live"),
    ("INVESTIGATE failures: cluster, common cause, triage note",
     "eval clustering groups the candidate's failures; triage prompt writes the note per cluster.", "tested"),
    ("Non-determinism",
     "Paired bootstrap and permutation test, A/A test of the same version, seeded runs.", "tested"),
    ("Judge must agree with humans (kappa)",
     "Calibration code and Label page exist; labels not collected yet, kappa not reached, gate says JUDGE_UNCALIBRATED.", "people"),
    ("Sample size decided by the pipeline",
     "Adaptive looks: first batch of 60, stop early when decided, capped by budget.", "tested"),
    ("Hidden segment regression",
     "Per language, bucket and persona tests with Holm correction; saved attack cases replayed on both versions.", "tested"),
    ("CI gate",
     "Tri-state gate (pass, fail, inconclusive); run 56eb03b3 got FAIL on bb-v1.12 (3 checks failed, 1 undecided, 3 passed); promote refuses without a pass.", "live"),
]
rows_h = 84
panel_h = 54 + 24 + max(len(mt), len(te)) * (rows_h + 10) + 8
d.group("5  HOW MT-01 AND TE-01 ARE AGENTIC: which agent or mechanism answers each line, with honest status", M - 20, y5, W - 2 * M + 40, panel_h,
        bg="#f8f9fa")
for col, (title, rows, color, bgc) in enumerate([
        ("MT-01  Adversarial borrower red-team agent", mt, RED, RED_BG),
        ("TE-01  Evaluation and regression harness", te, GREY, GREY_BG)]):
    x0 = M + col * (PW + 40)
    d.box(f"ph{col}", x0, y5 + 50, PW, title, bg=bgc, stroke=color, h=34, fs=17, sw=2, color=color)
    for i, (req, mech, st) in enumerate(rows):
        yy = y5 + 94 + i * (rows_h + 10)
        lab, sbg, sstroke, sstyle = STATUS[st]
        d.box(f"r{col}{i}a", x0, yy, 310, req, bg=WHITE, stroke=color, h=rows_h, fs=15, align="left")
        d.box(f"r{col}{i}b", x0 + 320, yy, PW - 320 - 150, mech, bg=WHITE, stroke=color, h=rows_h, fs=15, align="left")
        d.box(f"r{col}{i}c", x0 + PW - 140, yy, 140, lab, bg=sbg, stroke=sstroke, style=sstyle, h=rows_h, fs=14, sw=2)
y5_end = y5 + panel_h

# ------------------------------------------------------------------ 6. lifecycle strip
y6 = y5_end + 30
life = [
    ("l1", "BASELINE", "30 golden conversations on bb-v0, 29 judged: 0 of 29 pass (weak on purpose)", GREY_BG, GREY, "solid"),
    ("l2", "ARENA", "10 attacker personas, 1 attack each: 10 attacks, 9 failed", RED_BG, RED, "solid"),
    ("l3", "JUDGE", "every attack scored; failures need a cited turn", GREY_BG, GREY, "solid"),
    ("l4", "VERIFY", "replay 3 times, 2 must reproduce: 9 verified failures, 9 clusters (6 critical, 2 high, 1 medium)", GREY_BG, GREY, "solid"),
    ("l5", "PATCH", "bb-v0 > bb-v1.11 > bb-v1.12 (2 attempts)", BLUE_BG, BLUE, "solid"),
    ("l6", "HUMAN DECISION", "Go, Edit or Reject on the prompt diff (this run: auto-accept, both Go)", AMBER_BG, AMBER, "solid"),
    ("l7", "REGRESSION", "golden pass rate 3.8% > 20.8% (CI +0.06 to +0.28); 0 of 24 segments flagged", GREY_BG, GREY, "solid"),
    ("l8", "GATE: FAIL", "judge not calibrated; severe clusters open; 1 guard broke (P03). Passed: pass rate, segments, saved cases", GREY_BG, GREY, "solid"),
    ("l9", "RELEASE or NEXT CYCLE", "release locked (not promoted); human chooses another cycle. Cost $2.38 across 4,048 calls", AMBER_BG, AMBER, "dashed"),
]
LWd = (W - 2 * M - 8 * 26) / 9
life_h = 380
d.group("6  THE RUN LIFECYCLE, with the real numbers of run 56eb03b3 (10 personas, 2 patch attempts, 4,048 LLM calls, $2.38)", M - 20, y6, W - 2 * M + 40, life_h,
        bg="#f8f9fa")
for i, (k, t, s, bg, col, st) in enumerate(life):
    d.box(k, M + i * (LWd + 26), y6 + 64, LWd, f"{t}\n{s}", bg=bg, stroke=col, style=st, h=200, fs=14, sw=3 if k == "l8" else 2)
for a, b in zip(life, life[1:]):
    d.arrow(a[0], b[0])
d.arrow("l9", "l2", label="next cycle: attackers evolve, patcher tries again", color=AMBER, style="dashed", sa="b", sb="b",
        via=[(d.boxes["l9"]["x"] + LWd / 2, y6 + 64 + 200 + 56), (d.boxes["l2"]["x"] + LWd / 2, y6 + 64 + 200 + 56)], lab_seg=1)
d.text(M, y6 + 64 + 200 + 80,
       "Agents at work: attacker, simulator, target and judge in stages 1-4 and 7; coach feeds stage 2 of the next cycle; patcher in stage 5. "
       "Human: stages 6 and 9, plus calibration labels (outside the run).", fs=14, color="#495057")
y6_end = y6 + life_h

# ------------------------------------------------------------------ legend
y7 = y6_end + 30
d.legend(M, y7, [(RED_BG, "Red team (attack)"), (BLUE_BG, "Blue team (defend)"), (GREY_BG, "Judge, verify, target (neutral)"),
                 (AMBER_BG, "Human in the loop"), (GREEN_BG, "Data and storage")])
d.legend(M + 460, y7, [(PURPLE_BG, "ADAPTS (system changes behaviour)"), (TEAL_BG, "INVESTIGATES (digs into failures)"),
                       (STATUS["live"][1], "Status: built and run live"), (STATUS["tested"][1], "Status: built and tested"),
                       (STATUS["people"][1], "Status: needs people or data (dashed)")])
d.text(M + 980, y7 + 28, "Sources: docs/frontend/README.md, docs/demo/DEMO-SCRIPT.md, base/src/agentbase/arena/*, base/prompts/*,\n"
                          "base/config/{tactics,rules,suites,budget}.yaml, base/agent_versions/v0, problem statements MT-01 and TE-01.\n"
                          "Generated by base/scripts/make_agentic_diagram.py", fs=13, color="#868e96")

d.save("agentic-workflow", W, y7 + 200)
print("wrote", OUT / "agentic-workflow.excalidraw")
