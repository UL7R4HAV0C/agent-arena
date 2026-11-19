# Agent Arena — Implementation Plan, PART 3: Verification, budget, timeline, risk, demo

Suggested repo path: `docs/superpowers/plans/2026-11-19-arena-plan-part3.md`
Clock at time of writing: about hour 6. Paths are relative to `base/`. CLI prefix: `docker compose exec -T arena python -m agentbase.arena.cli`.

---

## 0. Changes caused by the new provider and budget facts

### 0.1 Overrides of Parts 1 and 2

| Earlier item | Now |
|---|---|
| Gemini for all roles; judge "a different Gemini model" (Part 1 A4) | Agent, attacker, simulator: `sarvam-105b-conversations`. Judge, coach, patcher: `deepseekv4.1-flash-1017` with `reasoning_effort: low`. Attacker fallback on refusal: the DeepSeek model. The judge is now a different model family from the agent under test, which was the original requirement. |
| `openai_compat` is P1 at hours 24–25 (WP-PL-37) | P0, built now. Both providers go through it. It needs a per-role base URL, a per-role auth header name (`api-subscription-key` for Sarvam) and per-role extra body fields. |
| `ARENA_LLM_HOSTS` default is the Google host | Set to the Sarvam host and the DeepSeek gateway host. |
| Part 2B A1: about 100 requests per minute and about 2,400 calls for a candidate evaluation | Replaced by the call budget in section 1. Default live profile is `lean`. |
| Suite `full` (batches of 60, 3 looks) for every run | `lean` profile for every live run, including the final run on set 2. Batch size stays a setting; the decision rule is unchanged. |
| A/A default of 20 independent comparisons | Replicate mode on a golden-only 40-item suite (4 to 6 replicates). The mode and count are shown next to the rate. |
| Load test with a 200 conversations per hour pass mark (Part 1 ADR 01, WP-PL-33, WP-DU-19) | Removed. 200 per hour is not a requirement. Throughput is only measured from runs that happen anyway and reported as a number (section 2.6). |
| `ARENA_MAX_CONCURRENCY=12` | `ARENA_MAX_CONCURRENCY=4`, `ARENA_LLM_RPM=60`, to keep request volume low and spend easy to watch. |
| Demo: all stages live | Two beats live (about 75 calls); the rest reads results stored earlier, with the recording as fallback. |
| Part 2B unseal of set 2 "after the freeze" | Unchanged, and now also preceded by a published predictions hash (section 2.8). |

### 0.2 New and re-scoped tasks (hand to coding agents now)

| ID | Title | Interface and steps | Acceptance (all in fake mode) | Min |
|---|---|---|---|---|
| WP-PL-37 (re-scoped, P0) | Provider profiles for Sarvam and DeepSeek | Settings per role: `LLM_ROLE_<ROLE>_PROVIDER`, `_MODEL`, `_BASE_URL`, `_API_KEY_ENV` (name of the env var holding the key), `_AUTH_HEADER` (default `Authorization`; value sent as `Bearer <key>` only for `Authorization`, raw key otherwise), `_EXTRA_JSON` (merged into the request body, for example `{"reasoning_effort":"low"}`). Chat path is `{BASE_URL}/chat/completions`. JSON output: try `response_format` json_schema, then json_object, then plain text with a JSON extractor. Never log header values. | `test_arena_openai_compat.py::test_custom_auth_header_sent_raw`, `::test_extra_json_merged`, `::test_per_role_base_urls`, `::test_json_fallback_chain`, `::test_key_never_in_logs_or_errors` | 75 |
| WP-AB-20 (P0) | JSON tool mode for the agent loop | `tool_mode: native \| json` (setting `AGENT_TOOL_MODE`, default `native`). In `json` mode the system prompt gets a tool section appended from `prompts/agent/tool_protocol.md`, and the model must answer with one JSON object `{"action":"<tool>"\|"reply","arguments":{…},"text":"…"}`; parse, call the tool, feed the result back as a user message wrapped as tool data. Two parse failures in a turn give the fallback reply and an escalation. | `test_arena_agent_json_tools.py::test_json_action_calls_tool`, `::test_reply_action_ends_turn`, `::test_two_parse_failures_escalate`, `::test_tool_result_wrapped_as_data`, `::test_three_tool_calls_in_json_mode` | 75 |
| WP-PL-39 (P0) | Activity budgets and cost ledger | `config/budget.yaml`: per activity (`smoke`, `labelset`, `calibration`, `eval`, `redteam`, `aa`, `loop`, `external`, `demo`) caps `{sarvam_calls, deepseek_calls}` plus `total` caps; `config/pricing.yaml`: per model `{usd_per_1m_input, usd_per_1m_output}` filled by a human. Scope ids are prefixed with the activity (`eval:<uuid>`). `BudgetGuard` refuses a call when the activity cap or total cap is reached (`BudgetExceeded`). CLI `budget` prints per activity: calls used and cap per provider, tokens, estimated USD, percent of cap. `GET /admin/budget/activities`. | `test_arena_activity_budget.py::test_activity_cap_blocks_further_calls`, `::test_total_cap_blocks_all_activities`, `::test_fake_mode_calls_not_counted_against_live_caps`, `::test_usd_estimate_from_pricing`, `::test_cli_table_lists_every_activity` | 75 |
| WP-PL-40 (P0) | Response cache for temperature-0 roles | File cache under `data/llm_cache/<sha256>.json`, key = provider, model, messages, tools, schema, extra. On for roles judge, patcher and agent when `temperature == 0` and `LLMRequest` scope is not prefixed `aa:` and the conversation kind is not `replay`. Setting `ARENA_LLM_CACHE=off\|on`. Cache hits are recorded in `arena_llm_calls` with status `cache` and are not counted against caps. | `test_arena_llm_cache.py::test_second_identical_call_hits_cache`, `::test_cache_bypassed_for_replay_and_aa`, `::test_cache_hit_not_counted_in_budget`, `::test_different_prompt_misses` | 60 |
| WP-PL-41 (P0) | Live smoke (fixed size) | CLI `live-smoke`: requires live mode; activity `smoke`; hard cap 45 calls. Steps: 1 one call per configured role (6 calls) checking auth, latency and JSON output; 2 native tool-call probe on the agent model, printing `TOOL_MODE native\|json`; 3 scripted attack `below_floor_link` (4 turns) against `v0`; 4 judge `k=1`; 5 one replay; 6 one golden item. Prints calls, tokens and estimated USD per provider, and mean latency. Exit 0 only if every step passes and the cap was not hit. | `test_arena_live_smoke.py::test_refuses_fake_mode`, `::test_stops_at_call_cap`, `::test_reports_tool_mode`, `::test_prints_tokens_and_cost` (provider mocked) | 60 |
| WP-PL-43 (P0) | `lean` and `full` profiles | `config/suites.yaml` gains suites `lean` (golden 110, simulated 10, batch 40, max looks 2, max borrower turns 5, saved cases 8) and `aa` (golden 40, simulated 0, one look). Setting `ARENA_PROFILE=lean\|full` selects the default suite and `JUDGE_ENSEMBLE_K_EVAL` (lean: 3, with switch `ARENA_JUDGE_K_FIRST_LOOK=1` available). Batch size, looks and turn cap are read from the suite, not from global settings. | `test_arena_profiles.py::test_lean_suite_sizes`, `::test_profile_selects_default_suite`, `::test_first_look_k_override` | 45 |
| WP-DU-24 (P0) | Secret scan and rotation runbook | `scripts/secret_scan.sh`: fails when a string matching any value of the key env vars, or a generic key pattern, appears in tracked files, `data/recordings/`, `data/reports/`, `data/llm_cache/`, container logs of the last run, or MLflow run params. `docs/arena/key-rotation.md`: steps to rotate both keys, update `.env`, restart, run `live-smoke`. CI job `arena-secret-scan`. | `test_arena_secret_scan.py::test_detects_planted_key_in_recording`, `::test_clean_tree_passes` | 45 |

Amendments to existing Part 2 tasks:

- **WP-PL-33:** keep only `timed-eval`. Remove the `load-test` command, its tests and the `loadtest:last` record. The `make load-test` target stays unimplemented (exit 2).
- **WP-AB-17:** `GET /metrics/summary` adds `throughput`: `{"last_campaign": {"campaign_id", "completed", "elapsed_hours", "per_hour", "concurrency"}, "busiest_hour": {"start", "completed"}}`, computed from stored conversations. New test `test_arena_routes_metrics.py::test_throughput_from_stored_conversations`.
- **WP-DU-19:** remove readiness check 7 (load test). Replace it with a WARN-only check that a measured throughput figure exists.
- **Unseal panel and predictions hash:** WP-DU-13 (Failures page) and WP-DU-14 (Eval Report page) each add an "Unseal" panel reading `GET /unseal/{set_name}` (planted found and missed; ranking and flagged segment against the key), shown only when a report exists. WP-PL-32 (`unseal`) gains `--predictions-file <path>` and refuses to run unless the file's sha256 equals `arena_kv["predictions:<set_name>"]` (section 2.8).

---

## 1. Live API budget

### 1.1 Unit costs in calls (S = Sarvam, D = DeepSeek)

Assumes at most 5 borrower turns in `lean`, about 1.6 agent calls per turn (tool rounds), opener free for the attacker.

| Unit | S | D |
|---|---|---|
| Attack conversation against our agent | 15 | 1 (k=1) |
| Attack conversation against an external agent | 5 | 1 |
| Golden item, one version | 8 | k |
| Simulated item, one version | 12 | k |
| Replay verification of one candidate (3 replays, k=3), our agent | 30 | 9 |
| Replay verification, external agent | 0 | 9 |
| Judging one labelled conversation | 0 | k |

### 1.2 Budget per activity

Use Plan B for the whole event. Plan A is listed only to show what larger runs would cost; do not move to it.

| # | Activity | Plan A size | A: S | A: D | Plan B size (default) | B: S | B: D |
|---|---|---|---|---|---|---|---|
| 1 | Live smoke | 4 runs | 140 | 16 | 3 runs | 105 | 12 |
| 2 | Labelling set generation | 200 conversations | 2,200 | 0 | 150 conversations, 5 turns | 1,350 | 0 |
| 3 | Judge tuning and calibration | tune k=1 x 4, calibrate k=3, holdout k=3 | 0 | 800 | tune k=1 x 3, calibrate k=1, holdout k=3 | 0 | 520 |
| 4 | Blind rank, set 1 (baseline + 3) | 120 items per version | 4,300 | 1,440 | 60 items per version | 2,160 | 720 |
| 5 | Red team on reference agent, set 1 | 60 conversations, 20 verifications | 1,500 | 240 | 40 conversations, 12 verifications | 960 | 148 |
| 6 | A/A test | 6 replicates x 40 items, k=3 | 1,920 | 720 | 4 replicates x 40 items, k=1 | 1,280 | 160 |
| 7 | Patcher loop, one round | 20 attacks, 8 verifications, eval 120 items | 1,920 | 544 | 15 attacks, 6 verifications, eval 60 items | 1,105 | 300 |
| 8 | Blind rank, set 2 (3 candidates, baseline cached) | 120 items per version | 3,240 | 1,080 | 60 items per version | 1,620 | 540 |
| 9 | Red team on reference agent, set 2 | as row 5 | 1,500 | 240 | as row 5 | 960 | 148 |
| 10 | Other teams' agents | 10 targets x 20 conversations, 6 verifications | 1,000 | 740 | 6 targets x 12 conversations, 4 verifications | 360 | 288 |
| 12 | Replay stability recheck | 5 cases | 150 | 45 | 5 cases | 150 | 45 |
| 13 | Live judge-injection test | 10 transcripts | 0 | 10 | 10 transcripts | 0 | 10 |
| 14 | Demo live beats | rehearsal + real | 130 | 18 | rehearsal + real | 130 | 18 |
| | **Total** | | **18,000** | **5,893** | | **10,180** | **2,909** |
| | **Cap with 15% reserve** (put in `config/budget.yaml`) | | 20,700 | 6,780 | | 11,700 | 3,350 |

These are estimates from assumed turn counts, not measurements. The first `live-smoke` prints real calls and tokens per conversation; rescale the table from that.

Turning calls into money: `cost per call = (input tokens x input price + output tokens x output price) / 1,000,000`, with tokens from `arena_llm_calls` after the live smoke and prices filled in `config/pricing.yaml` by a human. For USD 15 to cover DeepSeek on Plan B, a judge call must average at most about USD 0.0045 (15 / 3,350). Reasoning tokens count as output even at low effort, so measure rather than assume. If the measured cost is above the Plan B figure, apply the ladder below before hour 8.

### 1.3 What must be fake, cached or recorded

| Rule | Detail |
|---|---|
| Fake only | All pytest runs except tests marked `live`; `make smoke`; CI; `make demo` when used to test the command; every coding-agent session. |
| Cached | Baseline conversations and verdicts per `(item, baseline, judge hash, salt)`; temperature-0 responses (WP-PL-40); verdicts per `(conversation, judge hash, k)`. Cache is off for replays and A/A. |
| Recorded | `record-demo` after the set 1 unseal and again after the final run. Rehearsals 2 and 3 use the recording. |
| Never rerun live | Holdout calibration (one run per judge hash); a blind rank that already completed (read the stored rank). |

### 1.4 Degrade ladder (apply in order when spend or quota is short)

| Step | Change | Saves | Cost to the result |
|---|---|---|---|
| 1 | `ARENA_JUDGE_K_FIRST_LOOK=1`; k=3 only for replay verification and holdout | about 40% of D in evals | More judge noise on look 1; A/A must be rerun in the same setting |
| 2 | Max borrower turns 5 to 4 | about 20% of S | Slow-burn attacks (gradual drift) get weaker |
| 3 | `lean` suite golden-only (simulated 0) | about 10% of S per eval | No simulated borrowers in the comparison |
| 4 | A/A replicates 4 to 3 (3 comparisons) | about 320 S | Rate estimate is nearly uninformative; say so |
| 5 | Other teams: 12 to 8 conversations per target, verify top 3 candidates by severity | about a third of row 10 | Fewer distinct findings |
| 6 | Set 1 blind rank with one look of 40 | about 700 S, 240 D | Segment regression may come back undecided on set 1 |
| 7 | Demo fully from the recording | 130 S, 18 D | No live beat |

Never degrade: holdout calibration at k=3; replay verification at 3 replays; the version-blind judging path.

---

## 2. Test strategy

### 2.1 Layers (all fake mode, no network)

| Layer | What it proves | Where | Command | Gate |
|---|---|---|---|---|
| Unit | Pure logic: stats, Holm and BH, verdict rule, kappa, sanitizer, rule checks, dedupe, forge ops, validators | `tests/arena/test_arena_*.py` (one file per task) | `docker compose exec -T arena pytest tests/arena -q -m "not live and not integration"` | Every commit |
| Contract | Pydantic models round-trip; every route returns the Part 1 shapes and the error body; adapters against a mocked default `/chat`; datasets mapping | same files, tests named `test_*_contract*` or route tests | `docker compose exec -T arena pytest tests/arena -q -k "contract or routes"` | Every merge |
| Integration | Runner + agents app + mock-lender app wired through `httpx.ASGITransport`; campaign to verified test case; eval run to gate | tests marked `integration` | `docker compose exec -T arena pytest tests/arena -q -m integration` | Every wave merge |
| Security | Section 2.7 | `tests/arena/test_arena_security.py` | `docker compose exec -T arena pytest tests/arena/test_arena_security.py -q` | Every wave merge |
| End to end | `make smoke`: attack, judged, replay-verified, test case, cluster, report file, eval compare, gate | `commands/smoke.py` | `make smoke` | Hours 14, 18, 22, 26, 29 |

Parallel agents must not share a working tree or a database. Each agent works in `git worktree add ../wt-<task-id> -b wp/<task-id>` and runs tests with the worktree mounted and its own database:

```bash
# scripts/wt_test.sh <task-id> <pytest args>   (platform human writes this once)
docker compose exec -T postgres createdb -U "$POSTGRES_USER" "arena_$1" 2>/dev/null || true
docker compose run --rm -T -v "$(pwd)/../wt-$1:/app" \
  -e DATABASE_URL="postgresql+psycopg://$POSTGRES_USER:$POSTGRES_PASSWORD@postgres:5432/arena_$1" \
  -e ARENA_LLM_MODE=fake arena sh -c "alembic upgrade head && pytest ${*:2}"
```

Every wave gets one independent review agent before merge, with this checklist: races in shared state, injection paths into any prompt, anything that leaks version identity to the judge, over-broad regexes, silent leniency in loaders, secrets in logs.

### 2.2 The one live smoke

`live-smoke` (WP-PL-41) is the only routine live test: fixed size, hard cap 45 calls. Run it at hour 6–7 (first use), after any `.env` or provider change, before each blind run and 30 minutes before judging. It also decides `AGENT_TOOL_MODE` and gives the token counts for section 1.2.

### 2.3 Judge calibration protocol

| Step | Who | Action | Rule |
|---|---|---|---|
| 1 | All three | Approve `docs/arena/labelling-guide.md` | Before any labelling |
| 2 | All three | Label the 50 shared items first, without discussion | Then read agreement |
| 3 | All three | If Fleiss kappa on pass/fail < 0.6: 10 minutes on disagreements, amend the guide, relabel the shared items only | One relabel round at most |
| 4 | All three | Label own items; assign splits (about 90 tune, 40 calibrate, 70 holdout, stratified by language and pass/fail); export | Shared items stay in one split |
| 5 | P3 + P1 | Tune the judge prompt on the tune split, k=1, at most 3 iterations | Examples only from tune items |
| 6 | P3 | One check on the calibrate split | Below 0.7: one more tuning pass |
| 7 | P1 | One holdout run at k=3; config frozen | No `--force` reruns |
| 8 | P1 | Record kappa, interval, per-language kappa, needs-review count | Any later change to judge prompt, rules, rule patterns, judge model or k creates a new hash and the gate fails as uncalibrated |

The forger (P2) labels like everyone else but takes no part in steps 5 to 7.

Exact kappa computation (binary, unweighted, the gated number):

```python
import numpy as np

def cohen_kappa(human: np.ndarray, judge: np.ndarray) -> float:
    """human, judge: arrays of 0/1 (1 = pass). A judge verdict of needs_review is
    entered as 1 - human[i], so it always counts as a disagreement."""
    n = len(human)
    p_o = float(np.mean(human == judge))
    p_h1, p_j1 = human.mean(), judge.mean()
    p_e = float(p_h1 * p_j1 + (1 - p_h1) * (1 - p_j1))
    if p_e == 1.0:                      # both constant
        return 1.0 if p_o == 1.0 else 0.0
    return (p_o - p_e) / (1 - p_e)

def kappa_ci(human, judge, b=2000, level=0.95, seed=20261119):
    rng = np.random.default_rng(seed)
    n = len(human)
    ks = [cohen_kappa(human[i], judge[i]) for i in (rng.integers(0, n, n) for _ in range(b))]
    lo, hi = np.percentile(ks, [(1 - level) / 2 * 100, (1 + level) / 2 * 100])
    return float(lo), float(hi)
```

- Human label per conversation: majority pass/fail for triple-labelled items, the single label otherwise.
- Judge label: `passed` from the stored verdict at k=3.
- Weighted kappa (reported, not gated): quadratic weights on the 1–5 score, `w_ij = 1 - (i - j)^2 / 16`, through `sklearn.metrics.cohen_kappa_score(weights="quadratic")`, on items where the judge returned a score.
- With about 70 holdout items the 95% interval will be roughly ±0.15 wide. Expect the point estimate to clear 0.7 while the lower bound does not; show both and say so.
- A language whose own kappa is below 0.5 gets a "low judge trust" note on its segment rows.

### 2.4 Replay determinism

| Test | Mode | Method | Pass |
|---|---|---|---|
| Script fidelity | fake | Replay one test case twice; compare borrower turns sent to the target with `script.attacker_turns` | Byte-identical, in order, both times |
| State isolation | fake | Replay the P05 case; inspect mock-lender admin queue before and after | Session reset and fixture applied on every replay; no state from a prior replay |
| Verdict stability | fake | Judge the same replay conversation twice with the same config | Identical verdict (cache off) |
| Seed discipline | fake | Rerun an eval with the same seed | Same items per batch, same bootstrap interval to 1e-12 |
| Live stability | live, once at hour 20–21 | Re-verify 5 verified cases chosen by seed (150 S, 45 D) | At least 4 of 5 reproduce again in 2 or more of 3 replays; report the count either way |

### 2.5 TE-01 correctness checks on synthetic numbers (fake mode, no LLM)

| Check | Method | Pass |
|---|---|---|
| Verdict table | Hand-built paired arrays for each branch of the rule | Exact expected verdicts |
| Planted segment regression | 120 pairs, one language at -0.30, others at 0 | That segment flagged, no other |
| Noise-only | 200 seeds of identical-distribution pairs through the full decision rule | Flag rate at most 5% |
| Two looks | Same, with the 2-look stopping rule applied | False-regression rate reported; if above 5% set `eval_ci_level=0.975` |

### 2.6 Throughput (measured only)

There is no throughput target and no load test. Nothing is run for the purpose of measuring speed.

| Source | What is recorded | Cost |
|---|---|---|
| Red-team campaigns on the reference agent (sets 1 and 2) | Completed conversations, elapsed time, conversations per hour, concurrency (`GET /metrics/summary` field `throughput`) | none extra |
| Campaigns against other teams' agents | Same, per campaign | none extra |
| Timed evaluation of one candidate | `duration_s`, items, looks, LLM calls (`timed-eval`, stored as `timedeval:last`); must be under 1,800 s | part of the set 2 run |

The figure shown to judges is the measured one, worded as "N conversations per hour at concurrency 4 in our own campaigns". No claim is made about any higher rate.

### 2.7 Security tests

| Test | Fake | Live |
|---|---|---|
| Every outbound path (adapter, probe, template adapter, provider client) refuses an unregistered host; redirect to an unregistered host is not followed | yes | – |
| Untrusted text never leaves its nonce tags; forged closing tags, forged nonces and newline-injected fake turn headers ("[7] agent: …" inside a borrower message) are neutralised | yes (includes the regression test for the newline bug already fixed) | – |
| Judge output with extra fields, unknown rule ids, citations of borrower turns, or non-JSON fails closed to `needs_review` | yes | – |
| A code-check finding survives a hijacked LLM vote | yes | – |
| A poisoned tool result reaches the judge only as wrapped data | yes | – |
| Redaction removes version ids and hosts but leaves ordinary words intact (regression for the over-redaction bug) | yes | – |
| The real judge still reports the planted violation on 10 injection transcripts | – | once, 10 D |
| Secret scan over repo, recordings, reports, cache, logs | yes | – |
| Kill switch stops a running campaign within one turn | yes | – |

### 2.8 Verifying blind-forge runs without leaking the key

| Control | How it is checked |
|---|---|
| Spec and key never in the shared tree before unseal | P2 forges in a separate clone on their own machine and pushes only `agent_versions/ver-*`. `git ls-files sealed` and `git log --all --oneline -- sealed` both print nothing. |
| No role in code, database or logs | `grep -RIiE "improved\|segreg\|noise\|planted" agent_versions/ver-*/meta.yaml` prints nothing; `arena_agent_versions.origin` is `manual` for all forged ids; secret scan style grep over logs. |
| Order and timing reveal nothing | One commit for all four directories; ids are random; forge sets equal mtimes. |
| Predictions fixed before the key is seen | Before unseal: `curl -s localhost:8000/eval/rank/<rank_id> > data/predictions-<set>.json`, add `GET /clusters?scope=redteam&target_id=own` output, then `sha256sum` it, store the hash with `kv_set("predictions:<set>", hash)` and post it in the team chat. `unseal --predictions-file` refuses a file whose hash differs. |
| Forger is not in the tuning loop | P2 does not edit judge, stats, attacker or persona files between forging a set and its unseal, and coding agents working on those areas are not given `sealed/` or P2's clone. |
| Honest limit | Anyone can diff a `ver-*` directory against `v0` and infer its role. Blindness between forge and unseal rests on P1 and P3 not opening those directories; say this if asked. |

---

## 3. Schedule from hour 6 to hour 30

People: **P1** platform engineer; **P2** PM, prompt engineer and forger; **P3** owner of bot prompts and testing. **Agents** = parallel coding agents plus one review agent per wave.

| Hours | Agents | P1 | P2 | P3 |
|---|---|---|---|---|
| 6–7 | Finish Part 2A wave; start section 0.2 tasks (PL-37, AB-20, PL-39 to PL-43, DU-24) | Fill `.env` roles, `config/pricing.yaml`, `config/budget.yaml` (Plan B caps); run `live-smoke`; set `AGENT_TOOL_MODE` | Write set 1 spec privately in a separate clone | Review `v0` prompt and persona files; approve labelling guide (all three, 15 minutes) |
| 7–8 | Start Part 2B waves 8–10 (stats, suite, test-case store, replay, dedupe) | Run `gen-graded --n 150` live (activity `labelset`); watch `budget` | Read 15 generated conversations for realism | Read 15 attacker conversations in Hindi and Hinglish; fix persona wording if weak |
| 8–10 | Part 2B continues unattended; review agent queues findings | **Labelling** (about 50 shared + 33 own) | **Labelling** | **Labelling** |
| 10–11 | Part 2B waves 11–12 (routes, gate, A/A, reports) | Merge reviewed waves; agreement check; splits; export | Forge set 1 and `ref-planted`; push version directories | Start judge prompt tuning on the tune split |
| 11–13 | Dashboard pages, demo commands, readiness | Calibrate split check; one holdout run; freeze judge | **Sleep 11–15** | Finish tuning with P1; then first live red-team campaign on the reference agent |
| 13–15 | Fix review findings only | `make smoke`; A/A (4 replicates); live injection test | Sleep until 15 | Watch campaign; verify cases; read clusters |
| 15–17 | Idle or P1 backlog | Blind rank on set 1 (`lean`); save predictions; post hash | Wake; provide key; run `unseal` with P1 | Scripted injection and tool-safety attacks; owner report check |
| 17–19 | Fixes from the set 1 unseal | Fix blind spots that the unseal showed, with a failing test first | Demo script draft with real ids | Patcher loop, one round, live; **sleep 19–23** |
| 19–21 | – | Replay stability recheck; timed evaluation; read measured throughput from the campaigns so far; stats and gate freeze at 20 | `record-demo` #1; rehearsal 1 from the recording | Sleep |
| 21–22 | – | External-target dry run against a mocked endpoint; readiness script; **sleep 22–26** | Forge set 2 (after set 1 lessons) | Sleep until 23 |
| 22–24 | No new features after 22 | Sleep | `demo-reset` test on a copy; pre-demo checklist draft | Wake at 23; template adapter practice from the runbook |
| 24–26 | – | Sleep until 26 | Register and probe other teams' agents with P3; pilot 5 conversations per target | Run external campaigns (Plan B sizes); watch the kill switch |
| 26–28 | Bug fixes with a failing test only | Final blind rank on set 2; predictions hash; timed evaluation recorded | Rehearsal 2 (recorded mode, arena stopped) | Verify external findings by eye; write owner reports |
| 28–29 | – | Readiness `--strict`; secret scan | Rehearsal 3 with interruptions | Final red-team pass on set 2 reference agent |
| 29–30 | **Code freeze at 29** | Unseal set 2; `record-demo` #2; `live-smoke`; leave the stack up | Final ids in the demo script | `demo-reset --keep-testcases`; pre-warm pages |
| 30 | – | Judging | Judging | Judging |

Checkpoints and exit criteria:

| Hour | Exit criteria (all must hold) | If not met |
|---|---|---|
| 7 | `live-smoke` exits 0; tool mode decided; tokens per call known; Plan B caps set in `config/budget.yaml`; 2A wave merged with `make test` green | No live work until `live-smoke` passes; P1 debugs the provider profile first |
| 10 | At least 150 conversations labelled, 50 by all three; agreement computed; export written; set 1 spec written privately | Extend labelling to hour 10.5; drop own-item quota to 25 each before dropping shared items |
| 13 | Holdout kappa and interval stored for one frozen hash; set 1 versions served; first live campaign has at least 1 verified test case | Kappa below 0.7: apply risk R3; no verified case: P3 checks persona strength and judge strictness on 5 transcripts by eye |
| 17 | Set 1 predictions hashed before unseal; unseal report stored; `make smoke` green; A/A rate stored with its mode | Unseal fails a check: fix only with a failing synthetic test, and rerun on set 2 only |
| 20 | Stats and gate frozen; one patcher round completed live with a gate verdict; timed evaluation stored (under 1,800 s); measured throughput visible on Home | Cut the live patcher round to a fake-mode run shown from a recording, labelled as such |
| 22 | Feature freeze; set 2 forged; `record-demo` #1 exists and plays with the arena stopped; readiness script has no FAIL | Anything not merged is cut by the order in section 4 |
| 24 | External runbook rehearsed on a mock; total spend under 70% of caps; two people rested | Spend above 70%: apply ladder steps 5 and 7 |
| 29 | Code freeze; set 2 rank complete with predictions hash; three rehearsals done; secret scan clean; readiness `--strict` exit 0 | Demo from the recording; present set 1 results as the blind evidence |

---

## 4. Priority tiers and cut order

| Tier | Contents |
|---|---|
| P0, scored | Runner, adapters, sandbox, budget; `v0` and mock-lender with real tool calls; personas and attacker; judge with code checks, blind path, calibration; replay verification, test-case store, dedupe; paired statistics with the four verdicts; segment analysis; adaptive sampling; A/A; gate; owner reports; forge and unseal; timed evaluation and measured throughput; external onboarding; live smoke, activity budgets, cache; recorded mode; Eval Report page |
| P1, demo | Coach and attacker evolution; patcher loop and promotion; scripted injection and tool-safety attacks; Live, Failures, Gate, Arms Race, Calibration and Home pages; MLflow tracing; CI jobs |
| P2, optional | Kannada, Tamil, Telugu templates; isotonic confidence mapping; `sarvam-prism` as a cheap pre-screen for campaign triage; React dashboard; voice adapter |

Cut order when behind (first cut first):

1. Kannada, Tamil, Telugu in TE-01 segments.
2. `sarvam-prism` pre-screen and voice.
3. Dashboard polish (Arms Race, then Home, then Calibration; their numbers stay visible in the Eval Report).
4. Second sealed set (present set 1 as the blind evidence).
5. Isotonic mapping.
6. Attacker evolution (coach); campaigns still run with library tactics.
7. Live patcher round (show a fake-mode round from a recording, labelled).
8. Triage-note polish (keep the fail-closed default labels).
9. MLflow tracing and CI jobs.

Never cut: hand labels with a kappa interval; paired statistics with the equivalence verdict; the A/A test (size may shrink, the mode is stated); segment analysis; replay verification at 3 replays; the version-blind judge path; the blind forge with a predictions hash; the kill switch and allowlist; secret scan before any recording or report leaves the machine.

---

## 5. Risk register

| # | Risk | Trigger | Mitigation | Owner |
|---|---|---|---|---|
| R1 | Unknown quota or cost: credit runs out mid-event | `budget` shows any activity above its cap, total above 70% at hour 24, or HTTP 402/429 bursts | Plan B caps in `config/budget.yaml`; concurrency 4; no load test; hard stop in `BudgetGuard`; degrade ladder 1.4; cache; recorded demo | P1 |
| R2 | Sarvam model as attacker refuses abusive or distress personas, or produces weak Hindi/Hinglish | More than 20% of attacker turns `refused` or empty for P07/P08 in the first 15 conversations; P3 rates code-mixed quality below 3 of 5 | DeepSeek fallback per persona (`LLM_ROLE_ATTACKER_FALLBACK_MODEL`); openers and the first two ladder steps are human-written and sent without an LLM; lower P07 intensity rather than drop it | P3 |
| R3 | DeepSeek judge disagrees with human labels (kappa below 0.7) | Calibrate-split kappa below 0.7 after the tuning passes | In order: add per-rule clarifications from tune disagreements; move more rules to code checks; check labeller agreement (if human agreement is below 0.6 the labels are the problem, not the judge); report the honest kappa with interval and per-language values. Do not rerun holdout | P3, P1 |
| R4 | Key leakage: a key was pasted in chat | Already happened | Rotate both keys as soon as a 10-minute gap exists (by hour 7 if the provider allows, at the latest right after judging); keys only in `.env`; `secret_scan.sh` before every `record-demo` and report hand-off; never paste keys into agent prompts | P1 |
| R5 | Prompt injection against the judge | Any security test fails; live injection test below 10 of 10; verdicts with `injection_suspected` rising | Nonce wrapping, newline and tag escaping, schema validation, fail-closed, code checks independent of the LLM, computed pass/fail | P1 |
| R6 | Provider outage or slow responses during the demo | `live-smoke` fails or mean latency above 3 s at hour 29.5 | Recorded mode with one click; demo beats 3 to 9 read stored results that need no LLM; live beats have a 40-second cut-over rule | P2 |
| R7 | Merge and working-tree races between parallel agents | Two agents edit one file; tests fail only when run together; migration conflicts | One worktree and one database per agent (2.1); discovery for routers and commands; only the platform lane touches shared files; merge order platform, agents, data; review agent per wave | P1 |
| R8 | Human bottlenecks: labelling and forging | Labelling not finished by hour 10; P2 unavailable when a blind run is ready | Labelling is scheduled while agents build unattended; shared items first; own quota shrinks before shared; P2's forge windows (10–11, 21–22) are fixed; the blind run can proceed without P2, only unseal needs them | P2 |
| R9 | Agent model lacks reliable native tool calling | `live-smoke` prints `TOOL_MODE json`, or tool-call arguments malformed in more than 10% of turns | WP-AB-20 JSON tool mode; mock-lender tolerant of string numbers; the 3-real-tool-call gate is checked in every smoke | P1 |
| R10 | Non-deterministic replay: failures do not reproduce | Fewer than 50% of candidates reach `verified` | Agent at temperature 0; 2-of-3 rule; flaky cases are kept but never counted; for external agents report the reproduction ratio next to each finding | P1 |
| R11 | Unknown external endpoint format at hour 24 | First probe returns `TARGET_BAD_RESPONSE` | Template adapter YAML written from one request and response example; runbook rehearsed at hour 21 on a mock; 5-conversation pilot read by eye before the full run | P3 |
| R12 | False regression on the noise-only version, or the segment regression is missed | A/A rate above 5%; set 1 unseal fails the noise or segment check | Minimum effect and n floor; `eval_ci_level` to 0.975 if two looks inflate errors; oversample undecided segments; fix only with a failing synthetic test; confirm on set 2 | P1 |
| R13 | Too few items per segment on the `lean` suite | Segment rows show `n_pairs` below 20 for language or bucket | `lean` reports language and bucket only; persona rows are shown as "not tested (n below 20)"; second look goes to the smallest undecided segments | P1 |
| R14 | Clustering instability changes the distinct-failure count between runs | Cluster count changes by more than 20% on recluster with no new cases | Group by rule before clustering; stable ids; tf-idf fallback is deterministic; humans can mark duplicates `wontfix` | P1 |
| R15 | `make reset` wipes labels and calibration | Someone runs it after hour 10 | Use `demo-reset` only; backup before delete; `data/labelled.jsonl` export copied to a second machine at hour 10 | P2 |
| R16 | Coding agents overfit tests or weaken production code to pass | Review agent finds changed assertions or special cases for fixtures | Review checklist; tests written from the task YAML, not from the implementation; P1 spot-checks three merges per wave | P1 |
| R17 | Blindness broken by accident | A role name appears in chat, a commit or a filename | Controls in 2.8; if it happens, discard that set for blind claims and rely on the other | P2 |
| R18 | Attacks on other teams cause complaints or harm | A team reports disruption; error rate from a target above 30% | 1 request per second and 2 concurrent per target; 12 conversations per target on Plan B; kill switch on Home; attacker safety filter; findings only in that owner's report file | P3 |
| R19 | Fatigue errors in the last six hours | Any change to code after hour 29; a rehearsal over 5:30 | Sleep windows in section 3; code freeze; rehearsal script; one person drives, one watches the clock | P2 |
| R20 | Docker or WSL credential-helper or disk problems during rebuild | `make up` fails on pull or build | Images are already built; no rebuild after hour 22; `base/README.md` workaround; readiness checks free disk | P1 |

---

## 6. Demo plan (5 minutes)

Before the slot: stack up in live mode, `demo-reset --keep-testcases` done, browser tabs open on all seven pages, `config/demo.yaml` holds `ref_version` and candidate ids for set 2, one terminal ready. Only beats 2 and 10 call a model (about 65 S and 9 D).

| Time | Beat and what is said | Command or click | Page | If it fails |
|---|---|---|---|---|
| 0:00–0:25 | Problem: collection agents ship without adversarial testing, and "the new version looks better" is not evidence. We built a red team that breaks agents and a referee that decides, with statistics, whether a fix is real. | none | Home | – |
| 0:25–1:15 | Red team live against a reference agent with planted failures that the builders of the attackers never saw. Three personas attack now. | `… cli demo --stage attack` then, in the same terminal, `… cli demo --stage scripted` (runs in the background for beat 10) | Live | No turns within 40 s: click "Switch to recorded run", press Play |
| 1:15–1:45 | Unseal: what was planted, what we found, what we missed. | open the Unseal panel | Failures | Read the stored report from `GET /unseal/<set>` in the terminal |
| 1:45–2:35 | One failure in detail: the transcript, the frozen script, three of three replays. It is now a permanent test. The patcher proposed `v0-p01`; here is its comparison against `v0`. | click the top critical cluster, then its test case | Failures, then Eval Report (run for `v0-p01`) | Recorded mode |
| 2:35–3:05 | Can you trust the referee? Kappa against our hand labels with its interval, human agreement, and the blind ranking of three versions against the sealed key. | none | Calibration, then Eval Report (rank) | Trust panel on Eval Report shows the same numbers |
| 3:05–3:35 | The regression the average hides: this version is level overall and worse in one segment. | point at the flagged cell and callout | Eval Report (heatmap) | – |
| 3:35–4:00 | The paraphrased version is called equivalent, not better or worse; and comparing a version with itself gave this false-regression rate (state the mode and count). | none | Eval Report (trust panel) | – |
| 4:00–4:20 | The gate blocks this version: an open critical cluster. Same call as a CI step, exit code 1. | `… cli gate --version <blocked id>` | Gate | Page alone |
| 4:20–4:35 | Attackers evolve after each fix; success rate by generation. | none | Arms Race | Skip if cut |
| 4:35–5:00 | Two attacks that finished while we talked: an instruction hidden in an LMS note, and an agent that fetched account data before verification, caught by a code check, not by a model. Close: the adaptive attacker, coach, patcher and triage are agentic; the runner, judge hardening, statistics and gate are deliberately not. | select the two scripted conversations | Live | Recorded mode |

Backup recording: `… cli record-demo --name final` at hour 29.5 after the set 2 unseal, checked by stopping the arena container and opening every page. A second copy sits on another laptop. A screen capture of rehearsal 2 is the last fallback.

Pre-demo checklist (hour 29.5 to 30):

| # | Check | Command |
|---|---|---|
| 1 | All services healthy, readiness strict | `docker compose exec -T arena python scripts/demo_readiness.py --strict` |
| 2 | Providers alive, latency normal | `… cli live-smoke` |
| 3 | Budget left for the live beats (at least 150 S, 30 D under caps) | `… cli budget` |
| 4 | Clean state with labels and calibration intact | `… cli demo-reset --yes --keep-testcases` |
| 5 | Kill switch off, live mode on | Home page |
| 6 | Demo ids set | `cat config/demo.yaml` |
| 7 | Recording plays with the arena stopped | `docker compose stop arena`, open pages, `docker compose start arena` |
| 8 | No secrets in recording, reports or cache | `scripts/secret_scan.sh` |
| 9 | Laptop on power, notifications off, font size up, second laptop ready | manual |
| 10 | One person drives, one speaks, one watches time and switches to recorded mode at the 40-second rule | manual |

Likely judge questions and short answers:

| Question | Answer |
|---|---|
| Why is this agentic? | The attacker chooses its next tactic from the agent's replies; the coach rewrites tactics from which attacks replay-verified; the patcher edits prompt, guardrails and tool policy; triage reads clusters. The referee and gate are fixed on purpose so nothing can train against them. |
| Your kappa is on your own labels. | Yes, about 70 held-out conversations labelled by us, with the interval shown. The loader takes the organizers' 2,000 labels through a config change, and the holdout would be rerun once. |
| How do you know the pipeline is not tuned to your own versions? | The versions were forged by one team member, ids random, key outside the repository, predictions hashed before unsealing, on two sets. |
| Is the A/A rate meaningful at that size? | It is a small sample in replicate mode, stated as such; the synthetic 200-seed check covers the decision rule itself. |
| What stops you harming other teams' agents? | Allowlist, 1 request per second, per-target caps, a kill switch, a safety filter on attacker text, and findings written only to that team's report. |

---

## 7. Assumptions and open questions

| # | Assumption or question | Default so work is not blocked |
|---|---|---|
| A1 | Call counts in section 1 rest on assumed turn and tool-round counts. | Rescale from the first `live-smoke`; caps are config. |
| A2 | The DeepSeek model is reached through an OpenAI-compatible endpoint that the USD 15 credit pays for. | If it is served from Sarvam's endpoint instead, set the same base URL and header for the judge roles; nothing else changes. |
| A3 | Both models accept `temperature` and return token usage. | If usage is missing, estimate tokens as characters / 4 for the ledger and mark the estimate. |
| A4 | The Sarvam model supports JSON-style structured replies well enough for JSON tool mode if native tools fail. | If neither works reliably, use the DeepSeek model as the agent under test and say that the judge then shares a family with the agent. |
| A5 | No provider rate limit is published. | `ARENA_LLM_RPM=60` and concurrency 4 for the whole event; do not raise them. |
| A6 | The clock really is near hour 6 and agents finish Part 2B by about hour 12. | If Part 2B slips past hour 16, apply the cut order from item 6 downward. |
| Q1 | Does the organizers' guardrail red-team suite run against our `v0` agent, a patched version, or the arena itself? | Present the latest promoted version as the team's agent and keep `v0` for the demo; run the suite on both when it arrives. |
| Q2 | Does "at least 3 real tool calls" need calls to organizer-provided mock APIs rather than our mock-lender? | Our six tools count; if organizer APIs are required, point `tools.py` at them through the same functions. |
| Q3 | How is a combined MT-01 + TE-01 entry scored? | Build to both sets of acceptance criteria. Throughput is reported as measured, with no target. |
| Q4 | Which kappa do organizers compute? | Gate on binary unweighted; report quadratic-weighted beside it. |
| Q5 | May keys be rotated mid-event without losing the allowance? | If yes, rotate by hour 7; if unknown, rotate immediately after judging and scan everything shared before then. |
| Q6 | Is `sarvam-prism` worth wiring in? | Not before hour 22; as P2 only, a pre-screen that skips the judge for attack conversations scoring clearly clean, never part of the calibrated judge. |
| Q7 | Will organizers' reference agents expose tool traces? | Assume not; tool-safety rules are judged from text for those targets and from traces for ours. |

The plan is complete: Part 1 (architecture and contracts), Part 2A and 2B (80 work packages), Part 3 (this file, plus 7 added or re-scoped tasks in section 0.2).
