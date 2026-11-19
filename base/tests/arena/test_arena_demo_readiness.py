"""WP-DU-19: demo-readiness checks as pure functions of a gathered state (no network, no DB, no live LLM)."""

import copy
import importlib.util
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "demo_check.py"
NOW = datetime(2026, 11, 19, 12, 0, tzinfo=UTC)


@pytest.fixture(scope="module")
def dc():
    spec = importlib.util.spec_from_file_location("demo_check_under_test", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _ago(**kw) -> str:
    return (NOW - timedelta(**kw)).isoformat()


def prepared_state() -> dict:
    """A fully prepared live-mode system: every check is OK."""
    return {
        "now": NOW,
        "mode": "live",
        "errors": {},
        "missing_keys": [],
        "services": {
            n: (True, "ok") for n in ("postgres", "mlflow", "app", "migrate", "mock-lender", "agents", "arena", "dashboard")
        },
        "killed": False,
        "versions": [{"id": "v0", "origin": "baseline", "status": "promoted"}]
        + [{"id": f"f{i}", "origin": "manual", "status": "candidate"} for i in range(4)],
        "data": {
            "accounts": 200,
            "golden": 150,
            "stratification": {"cells_below_8": [], "segments_below_20": []},
            "labels": 120,
        },
        "calibration": {"hash": "a" * 64, "kappa_binary": 0.78, "forced": False, "n_holdout": 40},
        "eval_hash": "a" * 64,
        "loadtest": {"at": _ago(hours=1), "per_hour": 310.0, "llm_mode": "live", "passed": True},
        "timedeval": {
            "at": _ago(hours=1),
            "passed": True,
            "duration_s": 900.0,
            "llm_mode": "live",
            "status": "completed",
        },
        "aa": {"version": "v0", "rate": 0.02, "at": _ago(hours=3)},
        "recordings": ["demo-1"],
        "sealed": {"files": 1, "tracked": []},
        "smoke": {"at": _ago(minutes=30), "passed": True},
        "disk_free_gb": 40.0,
    }


def rows_by_number(dc, state) -> dict[int, tuple[str, str]]:
    return {int(c.split()[0]): (s, d) for c, s, d in dc.evaluate(state, NOW)}


def test_all_ok_on_prepared_fixture_state(dc):
    rows = dc.arena_checks(prepared_state(), NOW)
    assert len(rows) == 14
    assert [r[1] for r in rows] == ["OK"] * 14
    assert dc.exit_code(rows) == 0
    assert dc.exit_code(rows, strict=True) == 0


def test_stale_load_test_is_warn_never_fail(dc):
    # supervisor override of the plan: a stale or missing load test warns, a low per_hour never fails
    st = prepared_state()
    st["loadtest"]["at"] = _ago(hours=8, minutes=1)
    status, detail = rows_by_number(dc, st)[7]
    assert status == "WARN" and "stale" in detail and "make load-test" in detail
    st["loadtest"] = None
    assert rows_by_number(dc, st)[7][0] == "WARN"
    st["loadtest"] = {"at": "not a date", "per_hour": 5}
    assert rows_by_number(dc, st)[7][0] == "WARN"


def test_low_per_hour_is_ok_and_reported(dc):
    st = prepared_state()
    st["loadtest"]["per_hour"] = 12.5
    st["loadtest"]["passed"] = False
    status, detail = rows_by_number(dc, st)[7]
    assert status == "OK" and "per_hour=12.5" in detail


def test_uncalibrated_judge_is_fail(dc):
    st = prepared_state()
    st["calibration"] = None
    assert rows_by_number(dc, st)[6][0] == "FAIL"
    st = prepared_state()
    st["calibration"]["kappa_binary"] = 0.69
    status, detail = rows_by_number(dc, st)[6]
    assert status == "FAIL" and "0.69" in detail
    st = prepared_state()
    st["calibration"]["forced"] = True
    assert rows_by_number(dc, st)[6][0] == "FAIL"
    st = prepared_state()
    st["calibration"]["kappa_binary"] = 0.7  # boundary is inclusive
    assert rows_by_number(dc, st)[6][0] == "OK"


def test_hash_mismatch_is_fail(dc):
    st = prepared_state()
    st["eval_hash"] = "b" * 64
    status, detail = rows_by_number(dc, st)[13]
    assert status == "FAIL" and "make calibrate" in detail
    st["eval_hash"] = None  # no eval run yet is only a warning
    assert rows_by_number(dc, st)[13][0] == "WARN"


def test_strict_turns_warn_into_exit_1(dc):
    st = prepared_state()
    st["loadtest"] = None  # WARN only
    rows = dc.arena_checks(st, NOW)
    assert {r[1] for r in rows} == {"OK", "WARN"}
    assert dc.exit_code(rows) == 0
    assert dc.exit_code(rows, strict=True) == 1


def test_fail_exits_1_without_strict(dc):
    st = prepared_state()
    st["killed"] = True
    rows = dc.arena_checks(st, NOW)
    assert rows_by_number(dc, st)[3][0] == "FAIL"
    assert dc.exit_code(rows) == 1


def test_fake_mode_makes_live_only_checks_warn(dc):
    st = prepared_state()
    st["mode"] = "fake"
    st["timedeval"] = None
    st["loadtest"]["llm_mode"] = "fake"
    got = rows_by_number(dc, st)
    assert got[2][0] == "WARN" and "ARENA_LLM_MODE" in got[2][1]
    assert got[7][0] == "OK"
    assert got[8][0] == "WARN"
    st["timedeval"] = {"passed": True, "duration_s": 3.0, "llm_mode": "fake", "status": "completed"}
    assert rows_by_number(dc, st)[8][0] == "WARN"
    assert dc.exit_code(dc.evaluate(st, NOW)) == 0


def test_live_mode_missing_keys_and_missing_timed_eval_fail(dc):
    st = prepared_state()
    st["missing_keys"] = ["GEMINI_API_KEY"]
    status, detail = rows_by_number(dc, st)[2]
    assert status == "FAIL" and "GEMINI_API_KEY" in detail
    st = prepared_state()
    st["timedeval"] = None
    assert rows_by_number(dc, st)[8][0] == "FAIL"


def test_timed_eval_over_ceiling_or_not_passed_fails(dc):
    st = prepared_state()
    st["timedeval"]["duration_s"] = 1800.0
    assert rows_by_number(dc, st)[8][0] == "FAIL"
    st = prepared_state()
    st["timedeval"]["passed"] = False
    assert rows_by_number(dc, st)[8][0] == "FAIL"


@pytest.mark.parametrize(
    ("mutate", "num"),
    [
        (lambda s: s["services"].update(arena=(False, "URLError")), 1),
        (lambda s: s["services"].update(migrate=(False, "no alembic_version")), 1),
        (lambda s: s["versions"].pop(), 4),
        (lambda s: s["versions"].pop(0), 4),
        (lambda s: s["data"].update(golden=149), 5),
        (lambda s: s["data"].update(accounts=0), 5),
        (lambda s: s["data"].update(labels=0), 5),
        (lambda s: s["data"]["stratification"].update(cells_below_8=[{"language": "tamil"}]), 5),
        (lambda s: s["aa"].update(rate=0.051), 9),
        (lambda s: s.update(aa=None), 9),
        (lambda s: s.update(recordings=[]), 10),
        (lambda s: s.update(sealed={"files": 0, "tracked": []}), 11),
        (lambda s: s.update(sealed={"files": 1, "tracked": ["x.json"]}), 11),
        (lambda s: s["smoke"].update(passed=False), 12),
        (lambda s: s.update(disk_free_gb=2.0), 14),
        (lambda s: s["errors"].update(killed="boom") or s.update(killed=None), 3),
    ],
)
def test_each_check_fails_on_its_own_defect(dc, mutate, num):
    st = copy.deepcopy(prepared_state())
    mutate(st)
    got = rows_by_number(dc, st)
    assert got[num][0] == "FAIL", got[num]
    assert all(s != "FAIL" for n, (s, _) in got.items() if n != num)


def test_git_unavailable_or_stale_smoke_warns(dc):
    st = prepared_state()
    st["sealed"] = {"files": 1, "tracked": None}
    assert rows_by_number(dc, st)[11][0] == "WARN"
    st = prepared_state()
    st["smoke"]["at"] = _ago(hours=2, minutes=1)
    assert rows_by_number(dc, st)[12][0] == "WARN"
    st["smoke"] = None
    assert rows_by_number(dc, st)[12][0] == "WARN"


def test_every_non_ok_row_names_a_remediation(dc):
    st = prepared_state()
    st.update(mode="fake", killed=True, calibration=None, recordings=[], loadtest=None, timedeval=None, smoke=None)
    st["sealed"] = {"files": 0, "tracked": []}
    for _, status, detail in dc.evaluate(st, NOW):
        if status != "OK":
            assert "Fix:" in detail or "make " in detail or "curl " in detail, detail


def test_table_has_header_and_one_line_per_check(dc):
    table = dc.format_table(dc.evaluate(prepared_state(), NOW))
    lines = table.splitlines()
    assert lines[0].split("|")[0].strip() == "CHECK" and "STATUS" in lines[0] and "DETAIL" in lines[0]
    assert len(lines) == 15


def test_sealed_state_reads_only_names_and_counts(dc, tmp_path):
    (tmp_path / "set1.json").write_text(json.dumps({"secret": "do-not-read"}))
    out = dc._sealed_state(tmp_path)
    assert out["files"] == 1
    assert out["tracked"] is None or out["tracked"] == []  # tmp dir is outside any repo
    assert dc._sealed_state(tmp_path / "missing") == {"files": 0, "tracked": []}


def test_recordings_need_a_manifest(dc, tmp_path):
    (tmp_path / "good").mkdir()
    (tmp_path / "good" / "manifest.json").write_text("{}")
    (tmp_path / "empty").mkdir()
    assert dc._recordings(tmp_path) == ["good"]
    assert dc._recordings(tmp_path / "nope") == []
