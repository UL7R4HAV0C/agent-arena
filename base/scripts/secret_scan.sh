#!/usr/bin/env bash
# Secret scan (WP-DU-24). Fails (exit 1) when a key value or a generic key pattern appears in:
#   tracked files, data/recordings, data/reports, data/llm_cache, container logs of the last run, MLflow run params.
# Key values come from the environment (never from .env) and are never printed: output names only the
# source, the file path and the rule that matched.
#
# Environment:
#   SECRET_SCAN_ROOT        directory to scan (default: the base/ directory holding this script)
#   SECRET_SCAN_EXTRA_VARS  extra space-separated env var names whose values count as secrets
#   SECRET_SCAN_LOG_FILE    scan this file as "container logs" instead of calling docker compose
#   SECRET_SCAN_SKIP_LOGS=1 / SECRET_SCAN_SKIP_MLFLOW=1  skip those sources
#   MLFLOW_TRACKING_URI     MLflow to query for run params (skipped when unset or unreachable)
set -u
ROOT="${SECRET_SCAN_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
KEY_VARS="GEMINI_API_KEY OPENAI_COMPAT_API_KEY SARVAM_API_KEY ${SECRET_SCAN_EXTRA_VARS:-}"
MIN_LEN=8
# Generic key shapes: Google, OpenAI-style, GitLab, GitHub, AWS access key id, Slack.
GENERIC='AIza[0-9A-Za-z_-]{35}|sk-[A-Za-z0-9_-]{20,}|glpat-[A-Za-z0-9_-]{20}|gh[pous]_[A-Za-z0-9]{36}|AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{10,}'

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
umask 077
: > "$TMP/values"
n_values=0
for v in $KEY_VARS; do
  val="${!v-}"
  if [ "${#val}" -ge "$MIN_LEN" ]; then
    printf '%s\n' "$val" >> "$TMP/values"   # builtin printf: value never reaches a process argument list
    n_values=$((n_values + 1))
  fi
done
echo "secret_scan: root=$ROOT, key values loaded=$n_values (not shown), generic patterns on"

hits=0
# scan_list <label>: stdin is a NUL-separated file list; report files only, never matched text.
scan_list() {
  local label="$1" f
  while IFS= read -r -d '' f; do
    [ -f "$f" ] || continue
    if [ "$n_values" -gt 0 ] && grep -qIFf "$TMP/values" -- "$f" 2>/dev/null; then
      echo "LEAK [$label] key value found in: ${f#"$ROOT"/}"; hits=$((hits + 1))
    fi
    if grep -qIE -- "$GENERIC" "$f" 2>/dev/null; then
      echo "LEAK [$label] generic key pattern found in: ${f#"$ROOT"/}"; hits=$((hits + 1))
    fi
  done
}
# scan_stream <label> <file>: scan one stream saved to a file.
scan_stream() {
  scan_list "$1" < <(printf '%s\0' "$2")
}

cd "$ROOT" || { echo "secret_scan: cannot cd to $ROOT"; exit 2; }

# 1. tracked files (git when base/ is inside a work tree, otherwise a walk that skips env files and caches)
# Process substitution (not a pipe) so the hit counter is updated in this shell.
if command -v git >/dev/null 2>&1 && git -C "$ROOT" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  TOP="$(git -C "$ROOT" rev-parse --show-toplevel)"
  scan_list tracked < <(git -C "$ROOT" ls-files -z --full-name -- . | while IFS= read -r -d '' p; do printf '%s\0' "$TOP/$p"; done)
else
  scan_list tracked < <(find "$ROOT" \( -name .git -o -name .venv -o -name node_modules -o -name __pycache__ -o -name chroma_data \) -prune \
    -o -type f ! -name '.env' ! -name '.env.*' -print0)
fi

# 2. generated-data directories (all files, tracked or not)
for d in data/recordings data/reports data/llm_cache; do
  [ -d "$ROOT/$d" ] && scan_list "$d" < <(find "$ROOT/$d" -type f -print0)
done

# 3. container logs of the last run
if [ "${SECRET_SCAN_SKIP_LOGS:-0}" != "1" ]; then
  if [ -n "${SECRET_SCAN_LOG_FILE:-}" ]; then
    scan_stream logs "$SECRET_SCAN_LOG_FILE"
  elif command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then
    if docker compose logs --no-color --tail 5000 > "$TMP/logs.txt" 2>/dev/null; then
      scan_stream "container logs" "$TMP/logs.txt"
    else
      echo "secret_scan: note: docker compose logs unavailable, container logs skipped"
    fi
  else
    echo "secret_scan: note: docker not available, container logs skipped"
  fi
fi

# 4. MLflow run params
if [ "${SECRET_SCAN_SKIP_MLFLOW:-0}" != "1" ] && [ -n "${MLFLOW_TRACKING_URI:-}" ] && command -v curl >/dev/null 2>&1; then
  if curl -fsS --max-time 10 -X POST -H 'Content-Type: application/json' \
       -d '{"experiment_ids":[],"max_results":1000}' "${MLFLOW_TRACKING_URI%/}/api/2.0/mlflow/runs/search" \
       -o "$TMP/mlflow.json" 2>/dev/null; then
    scan_stream "mlflow run params" "$TMP/mlflow.json"
  else
    echo "secret_scan: note: MLflow unreachable, run params skipped"
  fi
fi

if [ "$hits" -gt 0 ]; then
  echo "secret_scan: FAIL, $hits leak(s). Rotate the keys (docs/arena/key-rotation.md) and purge the files above."
  exit 1
fi
echo "secret_scan: OK, no leaks found"
