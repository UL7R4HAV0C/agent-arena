"""`record-demo`: capture every GET the dashboard pages make into data/recordings/<name>/ for offline replay.

Writes manifest.json plus one <key>.json per captured GET (key = sha256 of path + sorted params, see
dashboard/recorded.py). Only GETs are sent, only to the arena API, and nothing under sealed/ is ever requested.
Exit codes: 0 recorded (the health check answered); 1 arena API unreachable or nothing captured; 2 bad arguments.
"""

import argparse
import importlib.util
import json
import re
import shutil
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from agentbase.arena.config import get_arena_settings

LIST_LIMIT = 20  # the Live page's page size; its listing key must match
MAX_RUNS = 20  # hard cap on eval runs expanded into segments/report/clusters/conversations
MAX_CONVERSATIONS = 40  # hard cap on conversations whose detail is captured
DEFAULT_UNSEAL_SETS = ("set1",)
_UUID_RE = re.compile(r"^[0-9a-fA-F-]{36}$")


class Fetcher(Protocol):
    def get(self, path: str, **params: Any) -> Any: ...


def _dashboard_dir() -> Path:
    for cand in (Path(__file__).resolve().parents[4] / "dashboard", Path("/app/dashboard")):
        if (cand / "recorded.py").is_file():
            return cand
    raise FileNotFoundError("dashboard/recorded.py not found")


def _load(name: str, filename: str) -> Any:
    d = _dashboard_dir()
    if str(d) not in sys.path:
        sys.path.insert(0, str(d))
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, d / filename)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def load_recorded() -> Any:
    return _load("recorded", "recorded.py")


def default_fetcher(arena_url: str | None) -> Fetcher:
    """The dashboard's own ArenaAPI client in live mode: the same code path the pages use."""
    return _load("dashboard_api", "api.py").ArenaAPI(base_url=arena_url, mode="live")


def _items(payload: Any) -> list[dict]:
    rows = payload.get("items") if isinstance(payload, dict) else payload
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def _id_of(row: dict) -> str | None:
    value = row.get("id") or row.get("eval_run_id") or row.get("conversation_id")
    return str(value) if value else None


class Recorder:
    def __init__(self, fetcher: Fetcher, out: Path) -> None:
        self.rec = load_recorded()
        self.fetcher, self.out = fetcher, out
        self.captured: dict[str, dict] = {}
        self.skipped: list[dict] = []

    def capture(self, path: str, **params: Any) -> Any | None:
        """GET once, store the payload, return it; None when the call failed (listed under skipped)."""
        p, clean = self.rec.normalise(path, params)
        if self.rec.is_sealed_path(p):
            self.skipped.append({"path": p, "params": clean, "error": "SEALED_PATH_REFUSED"})
            return None
        key = self.rec.request_key(p, clean)
        if key in self.captured:
            return json.loads((self.out / f"{key}.json").read_text(encoding="utf-8"))["payload"]
        payload = self.fetcher.get(p, **clean)
        if payload is None or (isinstance(payload, dict) and "error" in payload and len(payload) == 1):
            code = payload.get("error", {}).get("code") if isinstance(payload, dict) else "EMPTY"
            self.skipped.append({"path": p, "params": clean, "error": code})
            return None
        doc = {"path": p, "params": clean, "payload": payload}
        (self.out / f"{key}.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
        self.captured[key] = {"path": p, "params": clean}
        return payload


def record(
    fetcher: Fetcher,
    out: Path,
    *,
    name: str,
    campaign_id: str | None = None,
    rank_id: str | None = None,
    versions: list[str] | None = None,
    unseal_sets: tuple[str, ...] = DEFAULT_UNSEAL_SETS,
) -> dict:
    """Capture every page GET into `out` (created) and return the manifest. Raises RuntimeError without health."""
    out.mkdir(parents=True, exist_ok=True)
    r = Recorder(fetcher, out)
    if r.capture("/healthz") is None:
        raise RuntimeError(f"arena API health check failed: {r.skipped[-1]}")

    if versions is None:
        versions = [
            str(v.get("id") or v.get("version_id"))
            for v in _items(r.capture("/versions"))
            if v.get("id") or v.get("version_id")
        ]
    else:
        r.capture("/versions")
    target_ids = [i for i in (_id_of(t) for t in _items(r.capture("/targets"))) if i]

    conv_ids: list[str] = []

    def conversations(**params: Any) -> None:
        for row in _items(r.capture("/conversations", limit=LIST_LIMIT, **params)):
            cid = _id_of(row)
            if cid and cid not in conv_ids:
                conv_ids.append(cid)

    if campaign_id:
        r.capture(f"/campaigns/{campaign_id}")
        conversations(campaign_id=campaign_id)
    conversations()  # the Live page with a blank campaign box

    # Round page: the latest attack campaign (its default), its round table and per-version regression
    latest = _items(r.capture("/conversations", kind="attack", limit=1))
    round_campaign = campaign_id or (
        str(latest[0].get("campaign_id")) if latest and latest[0].get("campaign_id") else None
    )
    if round_campaign:
        r.capture(f"/rounds/{round_campaign}")
        for v in versions:
            r.capture(f"/rounds/{round_campaign}/regression", version_id=v)
    for v in versions:
        r.capture(f"/readiness/{v}")

    r.capture("/testcases")
    r.capture("/clusters")
    r.capture("/clusters", scope="redteam")
    for t in target_ids:  # the Failures and Gate pages are scoped to one target
        for row in _items(r.capture("/clusters", scope="redteam", target_id=t)):
            if _id_of(row):
                r.capture("/testcases", target_id=t, cluster_id=_id_of(row))
        for row in _items(r.capture("/testcases", target_id=t))[:MAX_CONVERSATIONS]:
            if _id_of(row):
                r.capture(f"/testcases/{_id_of(row)}")
        r.capture("/clusters", target_id=t, status="open")
    run_ids: list[str] = []
    for params in [{}, *({"candidate_version": v} for v in versions)]:
        for row in _items(r.capture("/eval/runs", **params)):
            rid = _id_of(row)
            if rid and rid not in run_ids:
                run_ids.append(rid)
    for rid in run_ids[:MAX_RUNS]:
        r.capture(f"/eval/runs/{rid}")
        r.capture(f"/eval/runs/{rid}/segments")
        r.capture(f"/eval/runs/{rid}/report")
        r.capture("/clusters", eval_run_id=rid)
        conversations(eval_run_id=rid)
    if rank_id:
        r.capture(f"/eval/rank/{rank_id}")
    r.capture("/eval/aa")
    for v in versions:
        r.capture("/eval/aa", version=v)
        r.capture("/gate", version=v)
    r.capture("/calibration")
    r.capture("/labels/agreement")
    r.capture("/labels/progress")
    r.capture("/metrics/arms-race")
    r.capture("/metrics/summary")
    for s in unseal_sets:
        r.capture(f"/unseal/{s}")  # the stored report only; the key file is never touched

    for cid in conv_ids[:MAX_CONVERSATIONS]:
        r.capture(f"/conversations/{cid}")

    manifest = {
        "name": name,
        "recorded_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "campaign_id": campaign_id,
        "rank_id": rank_id,
        "versions": versions,
        "files": len(r.captured),
        "entries": [{"key": k, **v} for k, v in sorted(r.captured.items())],
        "skipped": r.skipped,
        "synthetic_only": True,
    }
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    return manifest


def run(args: argparse.Namespace, fetcher: Fetcher | None = None) -> int:
    rec = load_recorded()
    if not rec.NAME_RE.fullmatch(args.name):
        print(f"record-demo: --name {args.name!r} must match {rec.NAME_RE.pattern}", file=sys.stderr)
        return 2
    for label, value in (("--campaign-id", args.campaign_id), ("--rank-id", args.rank_id)):
        if value and not _UUID_RE.fullmatch(value):
            print(f"record-demo: {label} {value!r} is not a UUID", file=sys.stderr)
            return 2
    root = Path(args.out_dir or get_arena_settings().recordings_dir)
    final, tmp = root / args.name, root / f".{args.name}.partial"
    shutil.rmtree(tmp, ignore_errors=True)
    versions = [v.strip() for v in args.versions.split(",") if v.strip()] if args.versions else None
    try:
        manifest = record(
            fetcher or default_fetcher(args.arena_url),
            tmp,
            name=args.name,
            campaign_id=args.campaign_id,
            rank_id=args.rank_id,
            versions=versions,
        )
    except (RuntimeError, OSError) as exc:
        shutil.rmtree(tmp, ignore_errors=True)
        print(f"record-demo failed: {exc}", file=sys.stderr)
        return 1
    shutil.rmtree(final, ignore_errors=True)  # re-recording a name replaces it
    tmp.rename(final)
    print(f"recorded {manifest['files']} GETs into {final} ({len(manifest['skipped'])} skipped)")
    return 0


def register(subparsers: "argparse._SubParsersAction") -> None:
    p = subparsers.add_parser("record-demo", help="capture the dashboard's GETs for offline replay")
    p.add_argument("--name", required=True, help="recording name (directory under the recordings dir)")
    p.add_argument("--campaign-id", default=None)
    p.add_argument("--rank-id", default=None)
    p.add_argument("--versions", default=None, help="comma list; default: every version the API lists")
    p.add_argument("--out-dir", default=None, help="recordings root (default: ARENA recordings_dir setting)")
    p.add_argument("--arena-url", default=None)
    p.set_defaults(handler=run)
