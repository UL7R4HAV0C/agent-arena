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
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import httpx

from agentbase.arena.config import get_arena_settings

log = logging.getLogger(__name__)

IS_PROMPT_TAG = "mlflow.prompt.is_prompt"
TEXT_TAG = "mlflow.prompt.text"
API = "/api/2.0/mlflow"
TIMEOUT_S = 3.0
SOURCE = "mlflow-artifacts:/prompt-registry-not-used"  # the server validates the scheme; prompts have no artifact
# top-level prompts/<dir> -> kind; live_smoke holds probes, not prompts
KINDS = {
    "attacker": "attacker",
    "judge": "judge",
    "coach": "coach",
    "patcher": "patcher",
    "simulator": "simulator",
    "personas": "persona",
}
SUFFIXES = {".md", ".yaml", ".yml", ".txt"}

_warned: set[str] = set()
_disabled = False
_disabled_at = 0.0  # monotonic time of the last transport failure
RETRY_AFTER_S = 30.0  # an unreachable registry is retried after this long (it used to stay off until a restart)
_known: dict[str, int] = {}  # prompt name -> latest registered version seen by this process
_backend: Backend | None = None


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
        """{"version": int, "sha256": str|None} of the newest version, or None when the prompt does not exist."""

    def register(self, name: str, text: str, tags: dict[str, str]) -> int: ...

    def list_prompts(self) -> list[dict]:
        """[{"name", "version", "sha256", "kind", "source_path"}] with the newest version of each prompt."""


class MlflowRestBackend:
    def __init__(self, base_url: str, transport: httpx.BaseTransport | None = None) -> None:
        self._client = httpx.Client(base_url=base_url.rstrip("/") + API, timeout=TIMEOUT_S, transport=transport)

    def _call(self, method: str, path: str, **kw: Any) -> httpx.Response:
        return self._client.request(method, path, **kw)

    def _versions(self, name: str) -> list[dict]:
        resp = self._call("GET", "/model-versions/search", params={"filter": f"name='{name}'", "max_results": 200})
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
        return {"version": int(v["version"]), "sha256": self._tags(v).get("sha256")}

    def register(self, name: str, text: str, tags: dict[str, str]) -> int:
        body = {"name": name, "tags": [{"key": IS_PROMPT_TAG, "value": "true"}]}
        resp = self._call("POST", "/registered-models/create", json=body)
        if resp.status_code != 200 and "RESOURCE_ALREADY_EXISTS" not in resp.text:
            resp.raise_for_status()
        all_tags = {TEXT_TAG: text, **tags}
        body = {"name": name, "source": SOURCE, "tags": [{"key": k, "value": v} for k, v in all_tags.items()]}
        resp = self._call("POST", "/model-versions/create", json=body)
        resp.raise_for_status()
        return int(resp.json()["model_version"]["version"])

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
            if kind is None or not f.is_file() or f.suffix not in SUFFIXES or f.name == "tool_spec.yaml":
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
    commit = _git_commit(Path(get_arena_settings().arena_prompts_dir))
    report: dict = {"registered": [], "unchanged": [], "errors": [], "dry_run": dry_run}
    for item in found:
        try:
            cur = be.latest(item.name)
            if cur is not None and cur.get("sha256") == item.sha256:
                _known[item.name] = cur["version"]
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
