"""Demo-day readiness check: confirms Postgres/Chroma/MLflow are all reachable,
and optionally wipes + re-seeds the toy demo data for a known-clean state.

Run from inside the app container (or locally with DATABASE_URL etc. set):
    python scripts/demo_check.py            # health check only
    python scripts/demo_check.py --reset    # wipe + re-seed toy demo data, then health check

Agent Arena readiness (run inside the arena container, it reads only stored results and never runs a load test):
    docker compose exec -T arena python scripts/demo_check.py [--strict] [--run-smoke]
prints a table "CHECK | STATUS | DETAIL" (STATUS is OK, WARN or FAIL, DETAIL ends with the command that fixes it) and
exits 0 when there is no FAIL (with --strict, no WARN either). Checks that need live mode or provider keys are WARN,
not FAIL, while the arena runs in fake mode. The 200-conversations-per-hour target is reported, never enforced.
--run-smoke runs `smoke` (fake mode only) and stores the result in arena_kv["smoke:last"] for check 12.

The --reset step is tied to demo/toy_graph.py's toy data — update it to match
whatever replaces the toy demo on hackathon day.
"""

import asyncio
import json
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import text

from agentbase.config import settings
from agentbase.db.models import Account
from agentbase.db.session import get_session
from agentbase.rag.ingest import get_vectorstore


def check_postgres() -> tuple[bool, str]:
    try:
        with get_session() as session:
            session.execute(text("SELECT 1"))
        return True, "reachable"
    except Exception as exc:
        return False, str(exc)


def check_chroma(collection_name: str) -> tuple[bool, str]:
    try:
        count = get_vectorstore(collection_name)._collection.count()
        return True, f"reachable, {count} chunk(s) in '{collection_name}'"
    except Exception as exc:
        return False, str(exc)


def check_mlflow() -> tuple[bool, str]:
    try:
        with urllib.request.urlopen(settings.mlflow_tracking_uri, timeout=5) as response:
            return response.status == 200, f"HTTP {response.status}"
    except urllib.error.URLError as exc:
        return False, str(exc)


def reset_toy_demo() -> None:
    from agentbase.demo.toy_graph import TOY_ACCOUNT_ID, TOY_COLLECTION, _seed

    get_vectorstore(TOY_COLLECTION).delete_collection()
    with get_session() as session:
        session.query(Account).filter_by(account_id=TOY_ACCOUNT_ID).delete()
        session.commit()
    _seed()


def run_base_checks(reset: bool) -> bool:
    """The original three checks (Postgres, Chroma, MLflow), unchanged. Returns True when all pass."""
    if reset:
        print("Resetting toy demo data...")
        try:
            reset_toy_demo()
        except Exception as exc:
            print(f"FAIL  Reset: {exc}")
            return False
        print("Reset done.\n")

    from agentbase.demo.toy_graph import TOY_COLLECTION

    checks = [
        ("Postgres", check_postgres()),
        ("Chroma", check_chroma(TOY_COLLECTION)),
        ("MLflow", check_mlflow()),
    ]

    ok = True
    for name, (passed, detail) in checks:
        print(f"{'PASS' if passed else 'FAIL'}  {name}: {detail}")
        ok = ok and passed
    return ok


# ------------------------------------------------------------------------------------------------ arena checks
OK, WARN, FAIL = "OK", "WARN", "FAIL"
Row = tuple[str, str, str]

MIN_KAPPA = 0.7
MIN_GOLDEN = 150
MIN_FORGED = 4
SMOKE_MAX_AGE = timedelta(hours=2)
TIMED_EVAL_CEILING_S = 1800
AA_MAX_RATE = 0.05
MIN_FREE_GB = 2.0
SERVICES = ("postgres", "mlflow", "app", "migrate", "mock-lender", "agents", "arena", "dashboard")
PROVIDER_KEYS = {  # provider name -> (where, [(field, label)])
    "gemini": ("base", [("gemini_api_key", "GEMINI_API_KEY")]),
    "openai_compat": (
        "arena",
        [("openai_compat_api_key", "OPENAI_COMPAT_API_KEY"), ("openai_compat_base_url", "OPENAI_COMPAT_BASE_URL")],
    ),
    "sarvam": ("arena", [("sarvam_api_key", "SARVAM_API_KEY")]),
}


def _age(value: Any, now: datetime) -> timedelta | None:
    """Age of an ISO timestamp (naive means UTC); None when missing or unparseable."""
    if not isinstance(value, str):
        return None
    try:
        at = datetime.fromisoformat(value)
    except ValueError:
        return None
    if at.tzinfo is None:
        at = at.replace(tzinfo=UTC)
    return now - at


def _hours(age: timedelta) -> str:
    return f"{age.total_seconds() / 3600:.1f}h"


def _probe_error(state: dict, key: str) -> str | None:
    err = state.get("errors", {}).get(key)
    return None if err is None else f"could not read {key}: {err}"


def _check_services(st: dict) -> Row:
    name = "1 services healthy"
    fix = "docker compose ps ; docker compose logs <service> ; docker compose restart <service>"
    svc = st.get("services", {})
    bad = [f"{n} ({svc[n][1]})" for n in SERVICES if n in svc and not svc[n][0]]
    missing = [n for n in SERVICES if n not in svc]
    if bad or missing:
        return name, FAIL, "not healthy: " + ", ".join(bad + [f"{n} (not probed)" for n in missing]) + f". Fix: {fix}"
    return name, OK, f"all {len(SERVICES)} services up, migrate finished"


def _check_llm_live(st: dict) -> Row:
    name = "2 live mode and keys"
    if st.get("mode") != "live":
        return (
            name,
            WARN,
            f"ARENA_LLM_MODE is {st.get('mode')!r}, not live. Fix: set ARENA_LLM_MODE=live in .env, "
            "then docker compose restart arena",
        )
    missing = st.get("missing_keys", [])
    if missing:
        return name, FAIL, f"live mode but unset: {', '.join(missing)}. Fix: add them to .env, then restart arena"
    return name, OK, "live mode, provider keys set (values never printed)"


def _check_kill(st: dict) -> Row:
    name = "3 kill switch off"
    err = _probe_error(st, "killed")
    if err:
        return name, FAIL, err
    if st.get("killed"):
        return name, FAIL, "kill switch is ON. Fix: curl -X POST http://localhost:8000/admin/resume"
    return name, OK, "off"


def _check_versions(st: dict) -> Row:
    name = "4 agent versions"
    err = _probe_error(st, "versions")
    if err:
        return name, FAIL, err
    versions = st.get("versions", [])
    base = [v for v in versions if v.get("origin") == "baseline"]
    forged = [v for v in versions if v.get("origin") == "manual"]
    if not base or len(forged) < MIN_FORGED:
        return (
            name,
            FAIL,
            f"{len(base)} baseline, {len(forged)} forged (need baseline and >= {MIN_FORGED}). "
            "Fix: python -m agentbase.arena.cli forge --help ; docker compose restart agents",
        )
    return name, OK, f"baseline {base[0]['id']} and {len(forged)} forged versions"


def _check_data(st: dict) -> Row:
    name = "5 accounts, golden, labels"
    err = _probe_error(st, "data")
    if err:
        return name, FAIL, err
    d = st.get("data", {})
    fix = "Fix: make seed-data"
    problems = []
    if d.get("accounts", 0) < 1:
        problems.append("no accounts")
    if d.get("golden", 0) < MIN_GOLDEN:
        problems.append(f"golden has {d.get('golden', 0)} items (need >= {MIN_GOLDEN})")
    strat = d.get("stratification") or {}
    if strat.get("cells_below_8") or strat.get("segments_below_20"):
        problems.append(
            f"stratification short ({len(strat.get('cells_below_8', []))} cells below 8, "
            f"{len(strat.get('segments_below_20', []))} segments below 20)"
        )
    if d.get("labels", 0) < 1:
        problems.append("no labels")
    if problems:
        return name, FAIL, "; ".join(problems) + f". {fix}"
    return name, OK, f"{d['accounts']} accounts, {d['golden']} golden, {d['labels']} labels, stratification ok"


def _check_calibration(st: dict) -> Row:
    name = "6 holdout calibration"
    err = _probe_error(st, "calibration")
    if err:
        return name, FAIL, err
    cal = st.get("calibration")
    if not cal:
        return name, FAIL, "no calibration run. Fix: make calibrate"
    if cal.get("forced"):
        return name, FAIL, "latest calibration was forced past the kappa gate. Fix: label more, then make calibrate"
    if cal.get("kappa_binary", 0.0) < MIN_KAPPA:
        return (
            name,
            FAIL,
            f"kappa_binary {cal.get('kappa_binary', 0.0):.2f} < {MIN_KAPPA}. "
            "Fix: relabel or retune the judge, make calibrate",
        )
    return name, OK, f"kappa_binary {cal['kappa_binary']:.2f}, n_holdout {cal.get('n_holdout', '?')}, not forced"


def _check_throughput(st: dict, now: datetime) -> Row:
    """WARN-only: a measured throughput figure exists (from /metrics/summary throughput). Never FAIL."""
    name = "7 measured throughput"
    fix = "Fix: run a campaign (make demo-live), the figure is measured from stored conversations"
    err = _probe_error(st, "throughput")
    if err:
        return name, WARN, err
    last = (st.get("throughput") or {}).get("last_campaign")
    per_hour = last.get("per_hour") if isinstance(last, dict) else None
    if not isinstance(per_hour, (int, float)) or per_hour <= 0:
        return name, WARN, f"no measured throughput yet. {fix}"
    busiest = (st.get("throughput") or {}).get("busiest_hour")
    extra = f", busiest hour {busiest['completed']}" if isinstance(busiest, dict) and "completed" in busiest else ""
    return name, OK, f"last campaign per_hour={per_hour} (target 200 is informational){extra}"


def _check_timed_eval(st: dict) -> Row:
    name = "8 timed eval"
    fix = "Fix: python -m agentbase.arena.cli timed-eval --help"
    err = _probe_error(st, "timedeval")
    if err:
        return name, WARN, err
    te = st.get("timedeval")
    live = st.get("mode") == "live"
    if not te:
        return name, FAIL if live else WARN, f"no timedeval:last stored. {fix}"
    dur = te.get("duration_s")
    if not te.get("passed") or not isinstance(dur, int | float) or dur >= TIMED_EVAL_CEILING_S:
        return (
            name,
            FAIL,
            f"timed eval did not pass (status={te.get('status')}, duration_s={dur}, "
            f"limit {TIMED_EVAL_CEILING_S}). {fix}",
        )
    if te.get("llm_mode") != "live":
        return name, WARN, f"duration_s={dur} measured in {te.get('llm_mode')} mode, not live. {fix}"
    return name, OK, f"duration_s={dur} < {TIMED_EVAL_CEILING_S}, live"


def _check_aa(st: dict) -> Row:
    name = "9 A/A false-regression rate"
    err = _probe_error(st, "aa")
    if err:
        return name, FAIL, err
    aa = st.get("aa")
    if not aa:
        return name, FAIL, "no aa:<version> result. Fix: make aa-test"
    if aa["rate"] > AA_MAX_RATE:
        return (
            name,
            FAIL,
            f"rate {aa['rate']:.3f} > {AA_MAX_RATE} for {aa['version']}. Fix: make aa-test after fixing noise",
        )
    return name, OK, f"{aa['version']} rate {aa['rate']:.3f} <= {AA_MAX_RATE}"


def _check_recording(st: dict) -> Row:
    name = "10 demo recording"
    rec = st.get("recordings", [])
    if not rec:
        return name, FAIL, "no recording directory with manifest.json. Fix: make record-demo (or demo --stage record)"
    return name, OK, f"{len(rec)} recording(s), e.g. {rec[0]}"


def _check_sealed(st: dict) -> Row:
    name = "11 sealed keys"
    sealed = st.get("sealed", {})
    if not sealed.get("files"):
        return name, FAIL, "no sealed key files. Fix: python -m agentbase.arena.cli forge --help (key goes to sealed/)"
    tracked = sealed.get("tracked")
    if tracked:
        return name, FAIL, f"tracked by git: {', '.join(tracked)}. Fix: git rm --cached <file> and ignore sealed/"
    if tracked is None:
        return (
            name,
            WARN,
            f"{sealed['files']} key file(s) exist but git is unavailable here to prove they are untracked. "
            "Fix: on the host run: git ls-files base/sealed",
        )
    return name, OK, f"{sealed['files']} key file(s), none tracked by git"


def _check_smoke(st: dict, now: datetime) -> Row:
    name = "12 smoke"
    fix = "Fix: python scripts/demo_check.py --run-smoke (fake mode)"
    sm = st.get("smoke")
    if not sm:
        return name, WARN, f"no smoke:last stored. {fix}"
    age = _age(sm.get("at"), now)
    if not sm.get("passed"):
        return name, FAIL, "last smoke run FAILED. Fix: make smoke, read the failing step"
    if age is None or age >= SMOKE_MAX_AGE:
        shown = "unknown age" if age is None else _hours(age) + " old"
        return name, WARN, f"last smoke passed but is stale ({shown}, limit 2h). {fix}"
    return name, OK, f"passed {_hours(age)} ago"


def _check_hash(st: dict) -> Row:
    name = "13 judge hash matches calibration"
    err = _probe_error(st, "hashes")
    if err:
        return name, FAIL, err
    cal = (st.get("calibration") or {}).get("hash")
    ev = st.get("eval_hash")
    if cal is None:
        return name, FAIL, "no calibration to compare with. Fix: make calibrate"
    if ev is None:
        return name, WARN, "no eval run yet, nothing to compare. Fix: make demo --stage eval"
    if ev != cal:
        return (
            name,
            FAIL,
            f"latest eval run used judge {ev[:12]}, calibrated judge is {cal[:12]}. "
            "Fix: make calibrate, then rerun the eval",
        )
    return name, OK, f"both {cal[:12]}"


def _check_disk(st: dict) -> Row:
    name = "14 free disk"
    free = st.get("disk_free_gb")
    if free is None:
        return name, FAIL, "could not read disk usage"
    if free <= MIN_FREE_GB:
        return (
            name,
            FAIL,
            f"{free:.1f} GB free (need > {MIN_FREE_GB}). "
            "Fix: delete old data/backups and recordings, or docker system prune (ask first)",
        )
    return name, OK, f"{free:.1f} GB free"


def evaluate(state: dict, now: datetime | None = None) -> list[Row]:
    """Pure: turn a gathered state into the 14 table rows (no I/O, so tests feed fixture states)."""
    now = now or state.get("now") or datetime.now(UTC)
    return [
        _check_services(state),
        _check_llm_live(state),
        _check_kill(state),
        _check_versions(state),
        _check_data(state),
        _check_calibration(state),
        _check_throughput(state, now),
        _check_timed_eval(state),
        _check_aa(state),
        _check_recording(state),
        _check_sealed(state),
        _check_smoke(state, now),
        _check_hash(state),
        _check_disk(state),
    ]


def _http_ok(url: str) -> tuple[bool, str]:
    try:
        with urllib.request.urlopen(url, timeout=5) as r:  # noqa: S310 - fixed internal compose URLs
            return 200 <= r.status < 300, f"HTTP {r.status}"
    except Exception as exc:  # noqa: BLE001
        return False, type(exc).__name__


def _migrate_state() -> tuple[bool, str]:
    """The one-shot migrate job is never 'healthy': it passed when the DB sits at the migration head."""
    try:
        with get_session() as session:
            current = session.execute(text("SELECT version_num FROM alembic_version")).scalar()
    except Exception as exc:  # noqa: BLE001
        return False, f"no alembic_version ({type(exc).__name__})"
    try:
        from alembic.config import Config
        from alembic.script import ScriptDirectory

        head = ScriptDirectory.from_config(Config("alembic.ini")).get_current_head()
    except Exception:  # noqa: BLE001 - alembic files not reachable: existence of the row is the best proof
        return current is not None, f"at {current}"
    return current == head, f"at {current}, head {head}"


def _gather_services(settings_: Any) -> dict[str, tuple[bool, str]]:
    import os

    dash = os.environ.get("DEMO_CHECK_DASHBOARD_URL", "http://dashboard:8501/_stcore/health")
    ok_pg, d_pg = check_postgres()
    svc: dict[str, tuple[bool, str]] = {
        "postgres": (ok_pg, d_pg),
        "mlflow": check_mlflow(),
        "mock-lender": _http_ok(settings_.mocklender_url.rstrip("/") + "/healthz"),
        "agents": _http_ok(settings_.agents_url.rstrip("/") + "/healthz"),
        "arena": _http_ok(settings_.arena_url.rstrip("/") + "/healthz"),
        "dashboard": _http_ok(dash),
        "migrate": _migrate_state(),
        # `app` only runs `tail -f /dev/null` and has no endpoint; this script runs inside the same image.
        "app": (True, "idle container, no endpoint"),
    }
    return svc


def _missing_keys(a: Any) -> list[str]:
    from agentbase.arena._base_compat import settings as base_settings
    from agentbase.arena.config import ROLES

    missing: list[str] = []
    for provider in sorted({a.role_provider(r) for r in ROLES}):
        where, fields = PROVIDER_KEYS.get(provider, ("", []))
        src = base_settings if where == "base" else a
        for field, label in fields:
            if not getattr(src, field, ""):
                missing.append(label)
    return sorted(set(missing))


def _sealed_state(sealed_dir: Path) -> dict:
    files = sorted(p for p in sealed_dir.glob("*.json")) if sealed_dir.is_dir() else []
    out: dict[str, Any] = {"files": len(files), "tracked": []}
    if not files:
        return out
    try:
        proc = subprocess.run(  # noqa: S603
            ["git", "ls-files", "--", *[p.name for p in files]],  # noqa: S607
            cwd=sealed_dir,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        out["tracked"] = None
        return out
    out["tracked"] = proc.stdout.split() if proc.returncode == 0 else None
    return out


def _recordings(root: Path) -> list[str]:
    if not root.is_dir():
        return []
    return sorted(p.name for p in root.iterdir() if (p / "manifest.json").is_file())


async def _gather_db(state: dict) -> None:
    """Read stored results through the arena repo; every probe fails on its own into state["errors"]."""
    from sqlalchemy import func, select

    from agentbase.arena.data import datasets, gen_golden
    from agentbase.arena.db import models as m
    from agentbase.arena.db import repo, repo_metrics
    from agentbase.arena.judge import calibration

    errors = state["errors"]

    async def kv(key: str) -> Any:
        raw = await repo.kv_get(key)
        return None if raw is None else json.loads(raw)

    async def probe(name: str, fn: Any) -> None:
        try:
            state[name] = await fn()
        except Exception as exc:  # noqa: BLE001
            errors[name] = f"{type(exc).__name__}: {exc}"

    async def killed() -> bool:
        return (await repo.kv_get("kill")) == "1"

    async def versions() -> list[dict]:
        return [{"id": v.id, "origin": v.origin, "status": v.status} for v in await repo.list_versions()]

    async def data() -> dict:
        golden = await asyncio.to_thread(datasets.load_dataset, "golden")
        accounts = await asyncio.to_thread(datasets.load_accounts)
        items = [{"language": g["language"], "bucket": g["bucket"], "intent": g.get("intent")} for g in golden]
        strat = gen_golden.check_stratification(items) if items else {"cells_below_8": [{}], "segments_below_20": []}
        n_labels = await repo._run(lambda s: s.scalar(select(func.count()).select_from(m.ArenaLabel)))
        return {"accounts": len(accounts), "golden": len(golden), "stratification": strat, "labels": int(n_labels)}

    async def calib() -> dict | None:
        r = await calibration.latest_holdout_report()
        if r is None:
            return None
        return {
            "hash": r.judge_config_hash,
            "kappa_binary": r.kappa_binary,
            "forced": r.forced,
            "n_holdout": r.n,
        }

    async def eval_hash() -> str | None:
        def fn(s: Any) -> str | None:
            E = m.ArenaEvalRun
            return s.scalars(select(E.judge_config_hash).order_by(E.created_at.desc()).limit(1)).first()

        return await repo._run(fn)

    async def aa() -> dict | None:
        def fn(s: Any) -> list[str]:
            return list(s.scalars(select(m.ArenaKV.value).where(m.ArenaKV.key.like("aa:%"))))

        results = [json.loads(v) for v in await repo._run(fn)]
        results = [r for r in results if isinstance(r, dict) and "rate" in r]
        if not results:
            return None
        return max(results, key=lambda r: str(r.get("at", "")))

    await probe("killed", killed)
    await probe("versions", versions)
    await probe("data", data)
    await probe("calibration", calib)
    await probe("eval_hash", eval_hash)
    await probe("aa", aa)
    await probe("throughput", repo_metrics.throughput)
    for key, name in (("timedeval:last", "timedeval"), ("smoke:last", "smoke")):
        await probe(name, lambda key=key: kv(key))
    if "calibration" in errors:
        errors["hashes"] = errors["calibration"]
    elif "eval_hash" in errors:
        errors["hashes"] = errors["eval_hash"]


def gather_state() -> dict:
    """Read the real system once. Never prints or returns secret values (only the NAMES of unset keys)."""
    from agentbase.arena.config import get_arena_settings

    a = get_arena_settings()
    state: dict[str, Any] = {"now": datetime.now(UTC), "mode": a.arena_llm_mode, "errors": {}}
    state["services"] = _gather_services(a)
    state["missing_keys"] = _missing_keys(a) if a.arena_llm_mode == "live" else []
    asyncio.run(_gather_db(state))
    state["recordings"] = _recordings(Path(a.recordings_dir))
    state["sealed"] = _sealed_state(Path(a.sealed_dir))
    try:
        state["disk_free_gb"] = (
            shutil.disk_usage(a.arena_data_dir if Path(a.arena_data_dir).exists() else ".").free / 1e9
        )
    except OSError:
        state["disk_free_gb"] = None
    return state


def arena_checks(state: dict | None = None, now: datetime | None = None) -> list[Row]:
    """The arena readiness rows `(check, status, detail)`; gathers the real state when none is given."""
    return evaluate(state if state is not None else gather_state(), now)


def run_smoke() -> tuple[bool, str]:
    """Run `smoke` in fake mode only and store the outcome in arena_kv["smoke:last"] (never in live mode)."""
    from agentbase.arena.config import get_arena_settings
    from agentbase.arena.db import repo

    if get_arena_settings().arena_llm_mode != "fake":
        return False, "smoke only runs in fake mode; skipped"
    proc = subprocess.run(  # noqa: S603
        [sys.executable, "-m", "agentbase.arena.cli", "smoke"],
        capture_output=True,
        text=True,
        timeout=900,
        check=False,
    )
    passed = proc.returncode == 0
    result = {"at": datetime.now(UTC).isoformat(), "passed": passed, "exit_code": proc.returncode}
    asyncio.run(repo.kv_set("smoke:last", json.dumps(result)))
    return passed, f"smoke exit code {proc.returncode}"


def format_table(rows: list[Row]) -> str:
    w = max(len(r[0]) for r in rows)
    lines = [f"{'CHECK'.ljust(w)} | STATUS | DETAIL"]
    lines += [f"{c.ljust(w)} | {s.ljust(6)} | {d}" for c, s, d in rows]
    return "\n".join(lines)


def exit_code(rows: list[Row], strict: bool = False) -> int:
    bad = {FAIL, WARN} if strict else {FAIL}
    return 1 if any(s in bad for _, s, _ in rows) else 0


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    strict = "--strict" in args
    base_ok = True
    if "--arena-only" not in args:
        base_ok = run_base_checks("--reset" in args)
        print()
    if "--run-smoke" in args:
        ok, msg = run_smoke()
        print(f"{'PASS' if ok else 'FAIL'}  smoke: {msg}\n")
    try:
        rows = arena_checks()
    except Exception as exc:  # noqa: BLE001
        rows = [("arena checks", FAIL, f"{type(exc).__name__}: {exc}. Run inside the arena container")]
    print(format_table(rows))
    code = exit_code(rows, strict)
    # The three original checks stay printed above but are informational here: Postgres and MLflow are covered by
    # check 1, and the toy Chroma check needs a Gemini key that fake mode does not have.
    verdict = "GO" if code == 0 else "NO-GO"
    suffix = "" if base_ok else " (original toy checks above reported a failure; informational)"
    print(f"\n{verdict}" + (" (strict)" if strict else "") + suffix)
    return code


if __name__ == "__main__":
    sys.exit(main())
