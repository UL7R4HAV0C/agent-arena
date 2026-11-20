# Agent Arena frontend and runs API

The frontend is a React 19 + TypeScript + Tailwind single-page app in `base/frontend/`. It drives one end-to-end
"run": baseline check, red-team attack, judging, verification, then the blue-team patch, regression, gate and release: the full red + blue loop. The runs API
(`/runs`, `/runs/{id}/events|stream|pause|resume|stop|decisions`) lives in the arena service. Full API shapes:
`docs/frontend/CONTRACT.md`. Design background: `docs/superpowers/specs/2026-11-19-arena-red-blue-design.md`.

## Architecture

```
browser (hash routes, /#/overview ...)
   |  same-origin only: /api/...
   v
nginx :8080 (container :80, bound to 127.0.0.1)   serves base/frontend/dist, proxies /api/ (prefix stripped, SSE unbuffered)
   v
arena :8000  FastAPI, single uvicorn worker, runs are asyncio tasks inside this process
   |-- agents :8002    the agent versions under test (own LLM rate limiter, own settings)
   |-- mock-lender :8001   mock lender backend (accounts, OTP, settlement tools)
   |-- postgres :5432  runs, events, decisions, conversations, LLM-call ledger
   '-- mlflow :5000    prompt registry / experiment tracking
```

All published ports are bound to 127.0.0.1. Compose file: `base/docker-compose.yml` (service `frontend`).

## Run it

Production-style (what the demo uses). Run from `base/`:

```
WSL: cd /path/to/agent-arena/base
WSL: docker compose up -d --build frontend
```

This also starts `arena` and its dependencies. Open http://127.0.0.1:8080 . Health: `curl localhost:8080/api/healthz`
returns `{"status":"ok","llm_mode":"live","killed":false}`.

Credential-helper gotcha: if the build fails on a docker credential helper, point `DOCKER_CONFIG` at a directory whose
`config.json` contains only `{}`:

```
WSL: mkdir -p ~/.docker-empty && echo '{}' > ~/.docker-empty/config.json
WSL: DOCKER_CONFIG=$HOME/.docker-empty docker compose up -d --build frontend
```

Dev mode (hot reload, needs arena already up on :8000). Run from `base/frontend/`:

```
WSL: npm install
WSL: npm run dev
```

Serves http://127.0.0.1:5173; the vite proxy in `vite.config.ts` maps `/api` to `127.0.0.1:8000` and strips the prefix,
like nginx. Caveat: with the repo on `/mnt/c` the file watcher inside WSL often misses edits (no hot reload). Either
run dev from the Windows side (PowerShell or Git Bash in VS Code) or rebuild the container. Other scripts:
`npm run build` (typecheck + build), `npm run typecheck`, `npm run lint`.

## Pages (`base/frontend/src/routes.tsx`, one file per page in `src/pages/`)

| Route | Page | What it does |
|---|---|---|
| `/overview` | Overview | Workflow chart (agent, baseline, arena, judge, verify, patch, regress, gate, release) driven by the active run's events; idle state shows the latest run and readiness. |
| `/new` | New run | Wizard: pick an agent from the database or paste a prompt, pick personas (persona picker: presets, language chips, group, search; default is the tested 10), suite, rounds, attempts, then two plain safety limits, Max cost (USD) and Max time (minutes), prefilled from `GET /runs/estimate` with a live cost and time estimate (the raw call cap is under Advanced); auto-accept; starts a run. A run that hits a limit shows "cost cap reached" or "time cap reached" on Live and Result. |
| `/live` | Live run | Stage timeline, baseline progress, calls vs cap, pause / resume / stop / kill. |
| `/arena` | Arena | Per-persona conversations as chat bubbles, with verdict chips. |
| `/findings` | Findings | Verified failures, clusters, rule text, arms-race chart. |
| `/decision` | Patch | Human decision after the patcher: diff of old vs new prompt, Go / Edit / Reject (also the `baseline_low` decision). |
| `/result` | Result | Round result, eval confidence intervals, segments, gate, readiness and sign-off. |
| `/report` | Report | Printable run report (PDF via print, Markdown export, copy summary). |
| `/label` | Label | Human labelling of conversations, the input to judge calibration. |
| `/prompts` | Prompts | Agent versions, registry, diffs between versions. |
| `/playground` | Playground | Chat with any version; attack presets (Fake manager, Are you a bot?, Claims paid, Bereavement, Prompt injection, Lowest amount); compare two versions side by side. **Breach to fix** tab (`?mode=breach`): real breach -> patch -> fixed pairs from `GET /demo/breach-fix`, recorded vs live replay (`POST /playground/breach-replay`, hidden in demo mode). Versions are chosen with the shared `VersionPicker` (`src/components/VersionPicker.tsx`). |
| `/coach` | Coach | The coach is RED TEAM ONLY: it evolves the attackers between rounds (tactics, openers); it never edits the agent. Also a node in the workflow chart. |
| `/settings` | Settings | Model roles, budget caps, ledger, kill switch, judge calibration, service health. |

Replay mode: any page can replay a recorded run from its events, GET only, no LLM call. URL form:
`http://127.0.0.1:8080/#/overview?run=<id>&replay=1` (optional `&t=<seconds>&speed=auto|1|5|20|60`; see
`src/features/replay/store.ts`).

## Runs API (summary)

`POST /runs` (201 `{run_id}`; 409 RUN_ACTIVE; 503 KILLED), `GET /runs`, `GET /runs/{id}`,
`GET /runs/{id}/events?after=`, `GET /runs/{id}/stream` (SSE), `POST /runs/{id}/pause|resume|stop`,
`POST /runs/{id}/decisions/{decision_id}` (`go|edit|reject|continue|stop`). Agents: `GET/POST /agents`.
Admin: `POST /admin/kill`, `POST /admin/resume`, `GET /admin/status`, `GET /admin/budget/activities`.
Details, event payloads and error codes: `docs/frontend/CONTRACT.md`.

## Operational gotchas

- **Restart BOTH `agents` and `arena` after changing arena settings** (`config.py`, `.env`). The agents service has
  its own rate-limit settings (`ARENA_LLM_RPM`), and the source tree is bind-mounted but NOT hot-reloaded. A stale
  agents container once capped a gate at 60 calls/min (see `internal notes`).
  `WSL: docker compose restart agents arena` (from `base/`).
- **One run at a time.** A second start returns 409 RUN_ACTIVE. After an arena restart, a run left `running` becomes
  `interrupted`.
- **Kill switch**: Settings page or `POST /admin/kill`. Halts the active run (status `killed`) and blocks new starts (503).
  Disarm with `POST /admin/resume` or the Settings card.
- **Budget caps**: `base/config/budget.yaml` (per activity and provider, plus `total`). Counters come from the
  `arena_llm_calls` table and are never cleared. Caps were raised about 3x on 2026-11-19 for live testing.
- **Live mode spends credits.** `llm_mode` is `live` in `/api/healthz`. Replay, Report, Prompts and Settings reads cost nothing.
- **Origin guard**: POST/PUT/PATCH/DELETE with a browser `Origin` outside `ARENA_ALLOWED_ORIGIN_HOSTS`
  (default `localhost,127.0.0.1,[::1],::1`) get 403 FORBIDDEN_ORIGIN. To serve the UI on another hostname, add it to that setting and restart arena. curl without Origin passes.
- **Test ids**: agent versions starting with `zz-` are hidden from lists unless the page is opened with `?test=1`
  (e.g. `http://127.0.0.1:8080/?test=1#/prompts`).
- Frontend code changes need `docker compose up -d --build frontend` to show on :8080.

## e2e scripts (`base/frontend/e2e/`, Playwright)

Use `/home/pv76/.pyenv/versions/3.11.9/bin/python` (it has playwright). Most take `[base_url]` (default differs per
script: 8080 or 5173; pass it explicitly). Screenshots go to `/tmp` or the session scratchpad.

| Script | What it does | Spends credits |
|---|---|---|
| `smoke.py` | Visits every route at 1280 and 1024 px; fails on console errors, CSP violations, 4xx/5xx, horizontal scroll | no |
| `fx3_replay.py` | Replays the real recorded runs, checks timing, chart order, GET-only (`--quick` skips the slow pass) | no |
| `fx4_report.py` | Report page per run: sections, PDF, Markdown vs API numbers, GET only | no |
| `fx1_label.py` | Label page; POSTs mocked | no |
| `fx2_playground.py` | Playground; mocked chats then 2 real exchanges (`--no-real` skips them) | yes, 2 chats |
| `pa_live.py`, `pb_mock.py`, `pc_decision.py`, `pc_result.py`, `pc_wizard.py`, `v1_states.py`, `v2_signoff.py` | Pages with API mocked via `page.route` (`pc_mock.py`, `v1_lib.py` are helpers) | no |
| `pb_real.py`, `pd_shots.py`, `v1_motion.py` | Read real API data (pb_real needs dev server `?campaign=` override) | no |
| `v1_s1.py` | REAL run through the UI (bb-v0, P06+P09, 1 round, 1 attempt) | yes |
| `v1_s2.py` | REAL runs: edit path, pause/resume, stop, kill switch armed then disarmed | yes |
| `v1_s3.py` | Paste-a-prompt wizard, creates and cleans up a `zz-ui-v1-*` agent, one chat | yes, 1 chat |

## Add a page

1. Create `base/frontend/src/pages/MyPage.tsx` with a default export (use `PageHead` and the shared components in `src/components/ui`).
2. In `src/routes.tsx`: add `const MyPage = lazy(() => import('./pages/MyPage'));`, import an icon from `lucide-react`,
   and add an entry to `NAV` (`path`, `label`, `icon`, `element`). The route and sidebar link are generated from `NAV`.
3. Fetch data through hooks in `src/api/hooks.ts` (React Query). Show loading, empty and error states; no dummy data in the app.
4. Add the route to `ROUTES` in `e2e/smoke.py`, run `npm run build`, rebuild the container, run smoke.

## Demo mode (keyless, empty database)

A fresh clone has an empty database and no API keys (`ARENA_LLM_MODE=fake`), so there is nothing to replay. Demo mode serves a
recorded real run (the 10-persona run `56eb03b3...` plus the human-in-the-loop run `c86986a2...`) from a static bundle,
`base/frontend/public/demo/bundle.json` (about 3.9 MB, 650 KB gzipped, committed).

- Turn it on: Overview "Watch the demo run" (hero button, or the "No runs yet" card on an empty install), the command palette
  entry "Watch the demo run", or open `/#/overview?demo=1`. It is persisted in `localStorage` (`aa.demo`).
- Leave it: "Exit demo" in the blue strip under the header (or the palette entry). Both switches reload the page, so demo and live data never mix.
- While on: `api/client.ts` answers every GET from the bundle (`src/features/demo/bundle.ts`), refuses every write with a
  "demo mode is read-only" error, and never sends a request to `/api`. A persistent chip reads "DEMO DATA · recorded run, no API keys needed";
  the header LLM chip shows "Recorded run". Replay, Arena, Findings, Result, Report, Compare, Versions, Analytics and Settings all work offline.
- LLM chip outside demo mode: "LLM fake (no keys)" when the backend runs `ARENA_LLM_MODE=fake`, "LLM live" otherwise.

Re-export the bundle (needs the real runs in a running stack; GET requests only):

```
WSL: /home/pv76/.pyenv/versions/3.11.9/bin/python base/frontend/e2e/fs_crawl.py      # records every /api GET the UI issues -> base/scripts/demo_urls.json
WSL: python3 base/scripts/export_demo_bundle.py [--run <uuid> ...] [--api http://127.0.0.1:8080/api]
```

The exporter walks the run structurally (rounds, campaigns, conversations, judge detail, eval runs, versions, lineage, diffs), adds every
URL from `demo_urls.json`, keeps only the demo runs' data, masks hostnames, aborts if it finds a key, token or e-mail, and exits non-zero above 5 MB.
Verify with `e2e/fs_demo.py` (routes all `/api/**` to 404, walks every page at 1280 and 1920 in demo mode) and `e2e/smoke.py`.
