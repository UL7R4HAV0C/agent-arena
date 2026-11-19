# Key rotation and secret scan runbook

The arena uses two provider keys, both read only from `base/.env` (git-ignored):

| Key | Env var | Used by |
|---|---|---|
| Primary provider (Gemini) | `GEMINI_API_KEY` | agent, attacker, coach, patcher, simulator, judge roles |
| Second provider (OpenAI-compatible, optional Sarvam voice) | `OPENAI_COMPAT_API_KEY` (and `SARVAM_API_KEY` if used) | judge ensemble second provider, voice adapter |

Rotate both as soon as there is a 10-minute gap with no running campaign, and always after a key was pasted in chat,
a ticket or a log. Never paste a key into an agent prompt or a commit.

## 1. Check for a leak first

```
WSL: cd /path/to/agent-arena/base
WSL: set -a; . ./.env; set +a    # load the keys into this shell only so the scan can compare values
WSL: bash scripts/secret_scan.sh
```

The scan reads the key values from the environment and never prints them. It fails (exit 1) and names the file and the
rule when a key value or a generic key shape (Google `AIza...`, `sk-...`, GitLab, GitHub, AWS, Slack) appears in tracked
files, `data/recordings/`, `data/reports/`, `data/llm_cache/`, the last `docker compose logs`, or MLflow run params
(when `MLFLOW_TRACKING_URI` is set and reachable). Extra variable names can be added with `SECRET_SCAN_EXTRA_VARS`.
Run it before every `record-demo` and before any report leaves the machine. A hit means purge the named file
(delete the recording or report and regenerate it after rotation); the key in it counts as exposed.

## 2. Rotate

1. Create the new key in the provider console (Google AI Studio for Gemini; the second provider's dashboard).
2. Revoke the old key in the same console immediately after the new one is created.
3. Edit `base/.env` in your editor: replace the value of `GEMINI_API_KEY` and `OPENAI_COMPAT_API_KEY` (and
   `SARVAM_API_KEY` if used). Keep the file out of git, chat and terminal output (do not `cat` it).
4. Restart the services that read the file (compose reads `.env` only at container start):

```
WSL: cd /path/to/agent-arena/base
WSL: docker compose up -d --force-recreate arena agents mock-lender dashboard
```

5. Run the fixed-size live smoke (hard cap 45 calls, small cost):

```
WSL: docker compose exec -T arena python -m agentbase.arena.cli live-smoke
```

   (`live-smoke` is delivered by WP-PL-41; until it exists, use `... cli smoke` for the service check.) Exit 0 means the
   new keys authenticate for every role.
6. Re-run the scan with the new values loaded (step 1). Only the new keys are compared, so the old key being present in
   an old file is caught by the generic pattern, not by value: delete old recordings and reports that predate rotation.

## CI

Job `arena-secret-scan` in `.gitlab-ci.yml` runs the generic-pattern scan over the repository on every change. It has no
key values (CI holds no provider keys), so value matching is local-only, which is why step 1 matters before hand-off.
