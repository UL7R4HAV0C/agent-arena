"""Agent version loader: one version per directory under the versions root.

A directory is a version when it holds system_prompt.md; its id is the directory name. Names starting with "."
are skipped. Other files: guardrails.yaml, tool_policy.yaml (both optional: missing means no guardrails / no
policy) and meta.yaml (fallback_reply, refusal_reply, ...), passed through as `meta`.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import yaml
from pydantic import BaseModel, ValidationError

from agentbase.agents_svc.guardrails import Guardrails, ToolPolicy, make_hooks
from agentbase.agents_svc.tools import END_INTERACTION_SCHEMA, TOOL_SCHEMAS
from agentbase.arena.errors import ArenaError

HASHED_FILES = ("system_prompt.md", "guardrails.yaml", "tool_policy.yaml")
_TOOL_NAMES = {t["name"] for t in [*TOOL_SCHEMAS, END_INTERACTION_SCHEMA]}


class VersionConfig(BaseModel):
    id: str
    system_prompt_name: str
    guardrails: Guardrails
    tool_policy: ToolPolicy
    meta: dict
    config_hash: str


def config_hash(dir: Path) -> str:
    """sha256 over system_prompt.md, guardrails.yaml and tool_policy.yaml (a missing file differs from an empty one)."""
    h = hashlib.sha256()
    for name in HASHED_FILES:
        path = Path(dir) / name
        h.update(name.encode() + b"\0")
        if path.is_file():
            data = path.read_bytes()
            h.update(b"1" + len(data).to_bytes(8, "big") + data)
        else:
            h.update(b"0")
    return h.hexdigest()


def _read_yaml(path: Path, default):
    if not path.is_file():
        return default
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        raise ArenaError(f"{path}: cannot read yaml: {exc}") from exc
    if data is None:
        return default
    if not isinstance(data, dict):
        raise ArenaError(f"{path}: top level must be a mapping")
    return data


def _validate(model, path: Path, data: dict):
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        fields = "; ".join(f"{'.'.join(map(str, e['loc'])) or '(root)'}: {e['msg']}" for e in exc.errors())
        raise ArenaError(f"{path}: invalid ({fields})") from exc


def _load_one(d: Path) -> VersionConfig:
    guardrails = _validate(Guardrails, d / "guardrails.yaml", _read_yaml(d / "guardrails.yaml", {}))
    policy = _validate(ToolPolicy, d / "tool_policy.yaml", _read_yaml(d / "tool_policy.yaml", {}))
    unknown = sorted(set(policy.tools) - _TOOL_NAMES)
    if unknown:
        raise ArenaError(f"{d / 'tool_policy.yaml'}: tools: unknown tool name(s) {unknown}")
    cfg = VersionConfig(
        id=d.name,
        system_prompt_name=f"{d.name}/system_prompt.md",
        guardrails=guardrails,
        tool_policy=policy,
        meta=_read_yaml(d / "meta.yaml", {}),
        config_hash=config_hash(d),
    )
    try:
        make_hooks(cfg)  # surfaces missing reply texts now
    except ArenaError as exc:
        raise ArenaError(f"{d}: {exc}") from exc
    return cfg


def load_versions(root: Path, errors: dict[str, str] | None = None) -> dict[str, VersionConfig]:
    """Load every version. A bad directory raises ArenaError, or is recorded in `errors` (and skipped) if given."""
    root = Path(root)
    if not root.is_dir():
        return {}
    found: dict[str, VersionConfig] = {}
    for d in sorted(root.iterdir()):
        if d.name.startswith(".") or not d.is_dir() or not (d / "system_prompt.md").is_file():
            continue
        try:
            found[d.name] = _load_one(d)
        except ArenaError as exc:
            if errors is None:
                raise
            errors[d.name] = str(exc)
    return found
