"""Store every prompt in the MLflow prompt registry (REST, no extra client dependency).

MLflow 3.x keeps a prompt as a registered model tagged ``mlflow.prompt.is_prompt=true`` whose versions carry the text
in the ``mlflow.prompt.text`` tag, so plain httpx calls against ``{MLFLOW_TRACKING_URI}/api/2.0/mlflow`` are enough
(``mlflow-tracing`` has no prompt registry and the full ``mlflow`` package is large). Prompt names may only use
``[A-Za-z0-9_.-]``, so ``arena/agent/v0`` is stored as ``arena.agent.v0``.

Never a hard dependency: ``register_agent_version`` and ``prompt_tag_for_role`` never raise and log a failure once.
``sync_all`` registers a prompt only when its sha256 differs from the latest registered version.
"""

from __future__ import annotations

import hashlib
import logging
import subprocess
import threading
import time
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

import httpx

from agentbase.arena.config import get_arena_settings

log = logging.getLogger(__name__)

IS_PROMPT_TAG = "mlflow.prompt.is_prompt"
TEXT_TAG = "mlflow.prompt.text"
TYPE_TAG = (
    "_mlflow_prompt_type"  # the SDK and UI only treat a version as a prompt version when this and IS_PROMPT_TAG are set
)
VERSION_TAGS = {IS_PROMPT_TAG: "true", TYPE_TAG: "text"}
API = "/api/2.0/mlflow"
TIMEOUT_S = 3.0
SOURCE = "mlflow-artifacts:/prompt-registry-not-used"  # the server validates the scheme; prompts have no artifact
# top-level prompts/<dir> -> kind (live_smoke holds the probe prompts of the live smoke test)
KINDS = {
    "attacker": "attacker",
    "judge": "judge",
    "coach": "coach",
    "patcher": "patcher",
    "simulator": "simulator",
    "personas": "persona",
    "live_smoke": "live_smoke",
}
SUFFIXES = {".md", ".yaml", ".yml", ".txt"}

_warned: set[str] = set()
_disabled = False
_disabled_at = 0.0  # monotonic time of the last transport failure
RETRY_AFTER_S = 30.0  # an unreachable registry is retried after this long (it used to stay off until a restart)
_known: dict[str, int] = {}  # prompt name -> latest registered version seen by this process
_backend: Backend | None = None
_sync_lock = threading.Lock()
_sync_state: dict[str, Any] = {
    "last_sync_at": None,  # last attempt (ok or not), ISO UTC
    "last_ok_at": None,  # last attempt that reached the server
    "last_error": None,
    "last_report": None,  # {registered, unchanged, errors, total}
    "trigger": None,  # startup | api | cli | background
}


@dataclass
class PromptItem:
    name: str
    kind: str
    source_path: str
    text: str

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()


class Backend(Protocol):
    def latest(self, name: str) -> dict | None:
        """{"version", "sha256", "tags_ok"?} of the newest version, or None when the prompt does not exist."""

    def register(self, name: str, text: str, tags: dict[str, str]) -> int: ...

    def list_prompts(self) -> list[dict]:
        """[{"name", "version", "sha256", "kind", "source_path"}] with the newest version of each prompt."""

    def versions(self, name: str) -> list[dict]:
        """[{"version", "sha256", "text", "created_at"}] oldest first; [] when the prompt does not exist."""

    def ping(self) -> int:
        """Number of registered prompts (one cheap call); raises when the server is unreachable."""


class MlflowRestBackend:
    def __init__(self, base_url: str, transport: httpx.BaseTransport | None = None) -> None:
        self._client = httpx.Client(base_url=base_url.rstrip("/") + API, timeout=TIMEOUT_S, transport=transport)

    def _call(self, method: str, path: str, **kw: Any) -> httpx.Response:
        return self._client.request(method, path, **kw)

    def _versions(self, name: str, tagged: bool = True) -> list[dict]:
        """Versions of a prompt. The server hides prompt versions from a search unless it filters on the prompt tag,
        and untagged (old, broken) versions only show up without it."""
        flt = f"name='{name}'" + (f" AND tags.`{IS_PROMPT_TAG}` = 'true'" if tagged else "")
        resp = self._call("GET", "/model-versions/search", params={"filter": flt, "max_results": 200})
        resp.raise_for_status()
        return resp.json().get("model_versions", [])

    @staticmethod
    def _tags(obj: dict) -> dict[str, str]:
        return {t["key"]: t["value"] for t in obj.get("tags", [])}

    def _newest(self, name: str) -> dict | None:
        versions = self._versions(name)
        return max(versions, key=lambda v: int(v["version"])) if versions else None

    def latest(self, name: str) -> dict | None:
        v = self._newest(name)
        if v is None:
            return None
        t = self._tags(v)
        return {
            "version": int(v["version"]),
            "sha256": t.get("sha256"),
            "tags_ok": all(t.get(k) == val for k, val in VERSION_TAGS.items()),
        }

    def repair_tags(self, name: str, version: int | None = None) -> None:
        """Add the prompt-version tags to every version of `name` that older code wrote without them.

        Without them mlflow.genai.load_prompt returns None and the UI shows an empty version. Only adds tags."""
        for v in self._versions(name, tagged=False):
            have = self._tags(v)
            for k, val in VERSION_TAGS.items():
                if have.get(k) != val:
                    body = {"name": name, "version": str(v["version"]), "key": k, "value": val}
                    self._call("POST", "/model-versions/set-tag", json=body).raise_for_status()

    def register(self, name: str, text: str, tags: dict[str, str]) -> int:
        body = {"name": name, "tags": [{"key": IS_PROMPT_TAG, "value": "true"}]}
        resp = self._call("POST", "/registered-models/create", json=body)
        if resp.status_code != 200 and "RESOURCE_ALREADY_EXISTS" not in resp.text:
            resp.raise_for_status()
        all_tags = {**VERSION_TAGS, TEXT_TAG: text, **tags}
        body = {"name": name, "source": SOURCE, "tags": [{"key": k, "value": v} for k, v in all_tags.items()]}
        resp = self._call("POST", "/model-versions/create", json=body)
        resp.raise_for_status()
        return int(resp.json()["model_version"]["version"])

    def versions(self, name: str) -> list[dict]:
        out = []
        for v in sorted(self._versions(name), key=lambda x: int(x["version"])):
            t = self._tags(v)
            ts = v.get("creation_timestamp")
            out.append(
                {
                    "version": int(v["version"]),
                    "sha256": t.get("sha256"),
                    "text": t.get(TEXT_TAG, ""),
                    "created_at": datetime.fromtimestamp(int(ts) / 1000, UTC).isoformat() if ts else None,
                }
            )
        return out

    def ping(self) -> int:
        params = {"filter": f"tags.`{IS_PROMPT_TAG}` = 'true'", "max_results": 1000}
        resp = self._call("GET", "/registered-models/search", params=params)
        resp.raise_for_status()
        return len(resp.json().get("registered_models", []))

    def list_prompts(self) -> list[dict]:
        out: list[dict] = []
        token = None
        while True:
            params: dict[str, Any] = {"filter": f"tags.`{IS_PROMPT_TAG}` = 'true'", "max_results": 100}
            if token:
                params["page_token"] = token
            resp = self._call("GET", "/registered-models/search", params=params)
            resp.raise_for_status()
            data = resp.json()
            for m in data.get("registered_models", []):
                v = self._newest(m["name"])
                if v is None:
                    continue
                t = self._tags(v)
                out.append(
                    {
                        "name": m["name"],
                        "version": int(v["version"]),
                        "sha256": t.get("sha256"),
                        "kind": t.get("kind"),
                        "source_path": t.get("source_path"),
                    }
                )
            token = data.get("next_page_token")
            if not token:
                return sorted(out, key=lambda r: r["name"])


class MemoryBackend:
    """In-memory registry for tests."""

    def __init__(self) -> None:
        self.prompts: dict[str, list[dict]] = {}

    def latest(self, name: str) -> dict | None:
        v = self.prompts.get(name)
        return {"version": len(v), "sha256": v[-1]["tags"].get("sha256")} if v else None

    def register(self, name: str, text: str, tags: dict[str, str]) -> int:
        self.prompts.setdefault(name, []).append({"text": text, "tags": dict(tags)})
        return len(self.prompts[name])

    def versions(self, name: str) -> list[dict]:
        return [
            {"version": i + 1, "sha256": v["tags"].get("sha256"), "text": v["text"], "created_at": None}
            for i, v in enumerate(self.prompts.get(name, []))
        ]

    def ping(self) -> int:
        return len(self.prompts)

    def list_prompts(self) -> list[dict]:
        return [
            {
                "name": n,
                "version": len(v),
                "sha256": v[-1]["tags"].get("sha256"),
                "kind": v[-1]["tags"].get("kind"),
                "source_path": v[-1]["tags"].get("source_path"),
            }
            for n, v in sorted(self.prompts.items())
        ]


def set_backend(backend: Backend | None) -> None:
    """Install a backend (tests) or None to go back to the MLflow server; also re-enables after a failure."""
    global _backend, _disabled, _disabled_at
    _backend = backend
    _disabled = False
    _disabled_at = 0.0
    _known.clear()
    _warned.clear()
    _sync_state.update(last_sync_at=None, last_ok_at=None, last_error=None, last_report=None, trigger=None)


def get_backend() -> Backend:
    global _backend
    if _backend is None:
        from agentbase.config import settings

        _backend = MlflowRestBackend(settings.mlflow_tracking_uri)
    return _backend


def _warn_once(key: str, exc: BaseException) -> None:
    if key in _warned:
        return
    _warned.add(key)
    log.warning("prompt registry %s failed (%s: %s); continuing without it", key, type(exc).__name__, exc)


def _slug(text: str) -> str:
    return "".join(c if c.isalnum() or c in "_-." else "_" for c in text)


def _git_commit(cwd: Path) -> str | None:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=cwd, capture_output=True, text=True, timeout=3, check=False
        )
        return out.stdout.strip() or None if out.returncode == 0 else None
    except Exception:
        return None


# ---- discovery ---------------------------------------------------------------------------------------


def discover(prompts_dir: Path | None = None, versions_dir: Path | None = None) -> list[PromptItem]:
    """Every prompt file on disk: agent version system prompts and everything under prompts/<known dir>/."""
    s = get_arena_settings()
    prompts_root = Path(prompts_dir if prompts_dir is not None else s.arena_prompts_dir)
    versions_root = Path(versions_dir if versions_dir is not None else s.arena_agent_versions_dir)
    items: list[PromptItem] = []
    if versions_root.is_dir():
        for d in sorted(p for p in versions_root.iterdir() if p.is_dir() and not p.name.startswith(".")):
            f = d / "system_prompt.md"
            if f.is_file():
                items.append(
                    PromptItem(
                        f"arena.agent.{_slug(d.name)}",
                        "agent",
                        f"agent_versions/{d.name}/system_prompt.md",
                        f.read_text(encoding="utf-8"),
                    )
                )
    if prompts_root.is_dir():
        for f in sorted(prompts_root.rglob("*")):
            rel = f.relative_to(prompts_root)
            kind = KINDS.get(rel.parts[0]) if len(rel.parts) > 1 else None
            if kind is None or not f.is_file() or f.suffix not in SUFFIXES:
                continue
            stem = ".".join(_slug(x) for x in (*rel.parts[:-1], f.stem))
            items.append(PromptItem(f"arena.{stem}", kind, f"prompts/{rel.as_posix()}", f.read_text(encoding="utf-8")))
    return items


# ---- operations --------------------------------------------------------------------------------------


def _tags(item: PromptItem, commit: str | None) -> dict[str, str]:
    tags = {"sha256": item.sha256, "source_path": item.source_path, "kind": item.kind}
    if commit:
        tags["git_commit"] = commit
    return tags


def sync_all(dry_run: bool = False, backend: Backend | None = None, items: list[PromptItem] | None = None) -> dict:
    """Register every prompt whose content differs from its latest registered version.

    Returns {"registered": [{name, version}], "unchanged": [name], "errors": [{name, error}], "dry_run": bool}; in a
    dry run "registered" lists what would be registered (version None). A connection failure raises, so the CLI and
    the API can say the registry is unreachable.
    """
    be = backend or get_backend()
    found = items if items is not None else discover()
    try:
        report = _sync_all(be, found, dry_run)
    except Exception as exc:  # unreachable or broken server: remember why, the caller still sees the raise
        _record_sync(None, f"{type(exc).__name__}: {exc}", dry_run)
        raise
    _record_sync(report, None, dry_run)
    return report


def _record_sync(report: dict | None, error: str | None, dry_run: bool) -> None:
    if dry_run:
        return
    now = datetime.now(UTC).isoformat()
    with _sync_lock:
        _sync_state["last_sync_at"] = now
        _sync_state["last_error"] = error or (report["errors"][0]["error"] if report and report["errors"] else None)
        if report is not None:
            _sync_state["last_ok_at"] = now
            _sync_state["last_report"] = {
                "registered": len(report["registered"]),
                "unchanged": len(report["unchanged"]),
                "errors": len(report["errors"]),
                "total": len(report["registered"]) + len(report["unchanged"]) + len(report["errors"]),
            }


def _sync_all(be: Backend, found: list[PromptItem], dry_run: bool) -> dict:
    commit = _git_commit(Path(get_arena_settings().arena_prompts_dir))
    report: dict = {"registered": [], "unchanged": [], "errors": [], "dry_run": dry_run}
    for item in found:
        try:
            cur = be.latest(item.name)
            if cur is not None and cur.get("sha256") == item.sha256:
                _known[item.name] = cur["version"]
                if cur.get("tags_ok") is False and not dry_run and hasattr(be, "repair_tags"):
                    be.repair_tags(item.name, cur["version"])
                    report.setdefault("repaired", []).append(item.name)
                report["unchanged"].append(item.name)
            elif dry_run:
                report["registered"].append({"name": item.name, "version": None})
            else:
                v = be.register(item.name, item.text, _tags(item, commit))
                _known[item.name] = v
                report["registered"].append({"name": item.name, "version": v})
        except httpx.TransportError:
            raise
        except Exception as exc:
            report["errors"].append({"name": item.name, "error": f"{type(exc).__name__}: {exc}"})
    return report


def list_registered(backend: Backend | None = None) -> list[dict]:
    return (backend or get_backend()).list_prompts()


def register_agent_version(version_id: str, backend: Backend | None = None) -> int | None:
    """Hook for the blue team: register agent_versions/<id>/system_prompt.md. Never raises; None on any failure."""
    global _disabled, _disabled_at
    if _disabled and time.monotonic() - _disabled_at >= RETRY_AFTER_S:
        _disabled = False
    if _disabled and backend is None:
        return None
    try:
        root = Path(get_arena_settings().arena_agent_versions_dir)
        f = root / version_id / "system_prompt.md"
        item = PromptItem(
            f"arena.agent.{_slug(version_id)}",
            "agent",
            f"agent_versions/{version_id}/system_prompt.md",
            f.read_text(encoding="utf-8"),
        )
        be = backend or get_backend()
        cur = be.latest(item.name)
        if cur is not None and cur.get("sha256") == item.sha256:
            _known[item.name] = cur["version"]
            return cur["version"]
        v = be.register(item.name, item.text, _tags(item, _git_commit(root)))
        _known[item.name] = v
        return v
    except Exception as exc:
        if isinstance(exc, httpx.TransportError):
            _disabled, _disabled_at = True, time.monotonic()  # unreachable: back off for RETRY_AFTER_S
        _warn_once("register", exc)
        return None


ROLE_PROMPTS = {
    "attacker": "arena.attacker.shared",
    "judge": "arena.judge.system",
    "coach": "arena.coach.system",
    "patcher": "arena.patcher.system",
    "simulator": "arena.simulator.system",
}


def prompt_tag_for_role(role: str) -> dict[str, str]:
    """Span tags {prompt_name, prompt_version} for a role, only when this process already knows the version."""
    name = ROLE_PROMPTS.get(role)
    if name is None or name not in _known:
        return {}
    return {"prompt_name": name, "prompt_version": str(_known[name])}


# ---- status, text and versions -----------------------------------------------------------------------


def sync_status(backend: Backend | None = None) -> dict:
    """Last sync (time, counts, error), what is on disk and whether MLflow answers right now. Never raises."""
    local = discover()
    out: dict[str, Any] = {
        "last_sync_at": _sync_state["last_sync_at"],
        "last_ok_at": _sync_state["last_ok_at"],
        "last_error": _sync_state["last_error"],
        "last_sync": _sync_state["last_report"],
        "local_prompts": len(local),
        "local_by_kind": dict(sorted(Counter(i.kind for i in local).items())),
        "mlflow_reachable": False,
        "registered_prompts": None,
        "in_sync": None,
    }
    try:
        be = backend or get_backend()
        out["registered_prompts"] = be.ping()
        out["mlflow_reachable"] = True
        out["in_sync"] = out["registered_prompts"] >= len(local) and (out["last_sync"] or {}).get("errors", 1) == 0
    except Exception as exc:
        out["mlflow_error"] = f"{type(exc).__name__}: {exc}"
    return out


def get_prompt(name: str, backend: Backend | None = None) -> dict | None:
    """Full text and every registered version of one prompt. The text on disk is `current`; registry versions are
    added when MLflow answers. None when the name is neither on disk nor registered."""
    item = next((i for i in discover() if i.name == name), None)
    versions: list[dict] = []
    registry_error = None
    try:
        versions = (backend or get_backend()).versions(name)
    except Exception as exc:
        registry_error = f"{type(exc).__name__}: {exc}"
    if item is None and not versions:
        return None
    latest_text = versions[-1]["text"] if versions else None
    return {
        "name": name,
        "kind": item.kind if item else None,
        "source_path": item.source_path if item else None,
        "text": item.text if item else latest_text,
        "sha256": item.sha256 if item else versions[-1]["sha256"],
        "in_registry": bool(versions),
        "registry_up_to_date": bool(item and versions and versions[-1]["sha256"] == item.sha256),
        "registry_error": registry_error,
        "versions": versions,
    }


def start_background_sync(retry_s: float = 30.0, max_tries: int = 10) -> threading.Thread:
    """Sync once at startup; an unreachable MLflow is retried every `retry_s` (the registry used to stay empty
    because nothing synced after the first failure)."""

    def run() -> None:
        for _ in range(max_tries):
            try:
                sync_all()
                _sync_state["trigger"] = "startup"
                return
            except Exception:
                time.sleep(retry_s)

    t = threading.Thread(target=run, name="prompt-sync", daemon=True)
    t.start()
    return t
