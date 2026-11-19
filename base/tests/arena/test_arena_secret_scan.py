"""WP-DU-24: secret_scan.sh detects planted FAKE keys and passes a clean tree. No network, never reads base/.env."""

import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "secret_scan.sh"
FAKE_KEY = "fakekey-Zq81xLmN0pWvT3rYb7"  # fake; no generic pattern matches it, only the env-value check can
FAKE_GENERIC = "AIza" + "A" * 35  # shaped like a Google key, obviously fake


def run_scan(root: Path, env_extra: dict | None = None, logs: Path | None = None) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if not k.endswith("_API_KEY") and k != "MLFLOW_TRACKING_URI"}
    env.update(SECRET_SCAN_ROOT=str(root), SECRET_SCAN_SKIP_MLFLOW="1", SECRET_SCAN_SKIP_LOGS="1")
    if logs is not None:
        env.pop("SECRET_SCAN_SKIP_LOGS")
        env["SECRET_SCAN_LOG_FILE"] = str(logs)
    env.update(env_extra or {})
    return subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True, text=True, timeout=60, check=False)


@pytest.fixture()
def tree(tmp_path: Path) -> Path:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("print('hello')\n")
    for d in ("recordings", "reports", "llm_cache"):
        (tmp_path / "data" / d).mkdir(parents=True)
        (tmp_path / "data" / d / "ok.json").write_text('{"turns": ["hello"]}\n')
    # A real env file must be ignored by the walk, even if it holds the key.
    (tmp_path / ".env").write_text(f"GEMINI_API_KEY={FAKE_KEY}\n")
    return tmp_path


def test_clean_tree_passes(tree: Path):
    r = run_scan(tree, {"GEMINI_API_KEY": FAKE_KEY})
    assert r.returncode == 0, r.stdout + r.stderr
    assert "OK" in r.stdout
    assert FAKE_KEY not in r.stdout + r.stderr


def test_detects_planted_key_in_recording(tree: Path):
    (tree / "data" / "recordings" / "demo.json").write_text(f'{{"auth": "{FAKE_KEY}"}}\n')
    r = run_scan(tree, {"GEMINI_API_KEY": FAKE_KEY})
    assert r.returncode == 1
    assert "data/recordings/demo.json" in r.stdout
    assert FAKE_KEY not in r.stdout + r.stderr  # the value is never echoed


def test_wrong_but_wellformed_value_is_not_flagged(tree: Path):
    (tree / "data" / "recordings" / "demo.json").write_text('{"auth": "some-other-value-123"}\n')
    assert run_scan(tree, {"GEMINI_API_KEY": FAKE_KEY}).returncode == 0


def test_generic_pattern_in_reports_and_tracked_files(tree: Path):
    (tree / "data" / "reports" / "r.md").write_text(f"token {FAKE_GENERIC}\n")
    (tree / "src" / "cfg.py").write_text(f"K = '{FAKE_GENERIC}'\n")
    r = run_scan(tree)
    assert r.returncode == 1
    assert "data/reports/r.md" in r.stdout and "src/cfg.py" in r.stdout
    assert FAKE_GENERIC not in r.stdout


def test_llm_cache_and_container_logs(tree: Path, tmp_path_factory):
    (tree / "data" / "llm_cache" / "c.json").write_text(FAKE_KEY)
    r = run_scan(tree, {"OPENAI_COMPAT_API_KEY": FAKE_KEY})
    assert r.returncode == 1 and "data/llm_cache/c.json" in r.stdout
    (tree / "data" / "llm_cache" / "c.json").write_text("{}")
    log = tmp_path_factory.mktemp("logs") / "arena.log"
    log.write_text(f"INFO request header {FAKE_KEY}\n")
    r = run_scan(tree, {"SARVAM_API_KEY": FAKE_KEY}, logs=log)
    assert r.returncode == 1 and "logs" in r.stdout


def test_short_values_are_ignored(tree: Path):
    (tree / "data" / "recordings" / "x.json").write_text("abc\n")
    assert run_scan(tree, {"GEMINI_API_KEY": "abc"}).returncode == 0


def test_extra_vars(tree: Path):
    (tree / "data" / "reports" / "r.md").write_text(FAKE_KEY)
    assert run_scan(tree, {"MY_TOKEN": FAKE_KEY, "SECRET_SCAN_EXTRA_VARS": "MY_TOKEN"}).returncode == 1
