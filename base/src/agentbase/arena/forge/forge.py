"""Blind forge: turn a private spec into new agent version directories plus a sealed key file.

Flow: spec (outside the repo) -> for each variant copy agent_versions/<base>/ to agent_versions/ver-<4 hex>/,
apply the ops in order, rewrite meta.yaml (id, parent_id; never a role) -> flatten all mtimes to one timestamp ->
write the key {id: role} to key_out. Any failure removes every directory created so far.

Safety checks (refusals raise ForgeRefused, the CLI maps them to exit 2):
  * key_out must not be tracked/untracked-but-visible inside the git repo (it must be git-ignored or outside it);
  * key_out must not exist already (it would overwrite the roles of an earlier set);
  * spec_path must not be tracked by git (unless allow_tracked_spec, used only for the shipped example spec).
Where git is unavailable (the arena container has no git binary and no .git), the check falls back to a path rule:
key_out must live under a directory named "sealed" or outside the agent_versions' parent (the project dir).
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from agentbase.agents_svc.guardrails import InputPattern, OutputPattern, ToolRule
from agentbase.agents_svc.tools import TOOL_SCHEMAS
from agentbase.arena.errors import ArenaError

ROLES = ("improved", "segreg", "noise", "ref-planted")
OPS = ("prompt_replace", "prompt_append", "prompt_file", "guardrail_add", "guardrail_remove", "tool_policy_set")
_TOOL_NAMES = {t["name"] for t in TOOL_SCHEMAS}
_ID_RE = re.compile(r"^ver-[0-9a-f]{4}$")


class ForgeError(ArenaError):
    """The spec is invalid or an op does not apply."""


class ForgeRefused(ArenaError):
    """A safety rule forbids running the forge (key location, tracked spec, existing key)."""


# --------------------------------------------------------------------------- git helpers (patchable in tests)
def _git(args: list[str], cwd: Path) -> subprocess.CompletedProcess | None:
    """Run git; None when the binary is missing or the call cannot run."""
    try:
        return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=15, check=False)
    except (OSError, subprocess.SubprocessError):
        return None


def _git_toplevel(path: Path) -> Path | None:
    start = path if path.is_dir() else path.parent
    while not start.exists() and start != start.parent:
        start = start.parent
    proc = _git(["rev-parse", "--show-toplevel"], start)
    if proc is None or proc.returncode != 0 or not proc.stdout.strip():
        return None
    return Path(proc.stdout.strip()).resolve()


def _inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _check_key_location(key_out: Path, versions_root: Path) -> None:
    key_out = key_out.resolve()
    top = _git_toplevel(key_out)
    if top is not None:
        if not _inside(key_out, top):
            return
        proc = _git(["check-ignore", "-q", str(key_out)], top)
        if proc is not None and proc.returncode == 0:
            return
        raise ForgeRefused(
            f"key file {key_out} is inside the git repo and not git-ignored; "
            "use a git-ignored path (e.g. sealed/) or one outside the repo"
        )
    project = versions_root.resolve().parent
    if _inside(key_out, project) and "sealed" not in key_out.relative_to(project).parts[:-1]:
        raise ForgeRefused(
            f"key file {key_out} is inside the project and not under a 'sealed' directory "
            "(git unavailable to check ignore rules)"
        )


def _check_spec_untracked(spec_path: Path) -> None:
    spec_path = spec_path.resolve()
    top = _git_toplevel(spec_path)
    if top is None:
        return
    proc = _git(["ls-files", "--error-unmatch", str(spec_path)], top)
    if proc is not None and proc.returncode == 0:
        raise ForgeRefused(f"spec {spec_path} is tracked by git; keep the spec private, outside the repo or untracked")


# --------------------------------------------------------------------------- spec parsing
def _fail(where: str, msg: str) -> ForgeError:
    return ForgeError(f"{where}: {msg}")


def _load_spec(spec_path: Path) -> dict[str, Any]:
    try:
        spec = yaml.safe_load(Path(spec_path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        raise ForgeError(f"{spec_path}: cannot read spec: {exc}") from exc
    if not isinstance(spec, dict):
        raise ForgeError(f"{spec_path}: top level must be a mapping")
    for key in ("set_name", "base_version"):
        if not isinstance(spec.get(key), str) or not spec[key]:
            raise _fail(str(spec_path), f"{key} must be a non-empty string")
    if not re.fullmatch(r"[A-Za-z0-9._-]+", spec["base_version"]) or spec["base_version"].startswith("."):
        raise _fail(str(spec_path), f"base_version {spec['base_version']!r} is not a plain directory name")
    variants = spec.get("variants")
    if not isinstance(variants, list) or not variants:
        raise _fail(str(spec_path), "variants must be a non-empty list")
    for i, v in enumerate(variants):
        where = f"variants[{i}]"
        if not isinstance(v, dict):
            raise _fail(where, "must be a mapping")
        if v.get("role") not in ROLES:
            raise _fail(where, f"role {v.get('role')!r} must be one of {list(ROLES)}")
        if not isinstance(v.get("ops", []), list):
            raise _fail(where, "ops must be a list")
        seg = v.get("regressed_segment")
        if seg is not None and not (isinstance(seg, dict) and {"dimension", "value"} <= set(seg)):
            raise _fail(where, "regressed_segment must be null or {dimension, value}")
        pf = v.get("planted_failures", [])
        if not isinstance(pf, list) or not all(isinstance(p, dict) and "rule_id" in p for p in pf):
            raise _fail(where, "planted_failures must be a list of {rule_id, description, trigger_hint}")
    return spec


# --------------------------------------------------------------------------- ops
def _read_yaml_dict(path: Path) -> dict:
    if not path.is_file():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def _write_yaml(path: Path, data: dict) -> None:
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")


def _apply_op(d: Path, op: Any, spec_dir: Path, where: str) -> None:
    if not isinstance(op, dict) or op.get("op") not in OPS:
        raise _fail(where, f"op must be a mapping with op in {list(OPS)}, got {op!r}")
    name = op["op"]
    prompt = d / "system_prompt.md"

    def need(*keys: str) -> None:
        missing = [k for k in keys if k not in op]
        if missing:
            raise _fail(where, f"{name} is missing {missing}")

    if name == "prompt_replace":
        need("find", "replace")
        if not isinstance(op["find"], str) or not op["find"] or not isinstance(op["replace"], str):
            raise _fail(where, "prompt_replace: find must be a non-empty string and replace a string")
        text = prompt.read_text(encoding="utf-8")
        if op["find"] not in text:
            raise _fail(where, f"prompt_replace: text {op['find'][:60]!r} not found in system_prompt.md")
        prompt.write_text(text.replace(op["find"], op["replace"]), encoding="utf-8")
    elif name == "prompt_append":
        need("text")
        if not isinstance(op["text"], str):
            raise _fail(where, "prompt_append: text must be a string")
        text = prompt.read_text(encoding="utf-8")
        if text and not text.endswith("\n"):
            text += "\n"
        prompt.write_text(text + op["text"] + ("" if op["text"].endswith("\n") else "\n"), encoding="utf-8")
    elif name == "prompt_file":
        need("path")
        src = Path(str(op["path"]))
        src = src if src.is_absolute() else spec_dir / src
        try:
            content = src.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise _fail(where, f"prompt_file: cannot read {src}: {exc}") from exc
        prompt.write_text(content, encoding="utf-8")  # replaces the whole prompt
    elif name == "guardrail_add":
        need("kind", "id", "regex", "action")
        kind = op["kind"]
        if kind not in ("input", "output"):
            raise _fail(where, f"guardrail_add: kind {kind!r} must be input or output")
        model = InputPattern if kind == "input" else OutputPattern
        try:
            entry = model.model_validate({"id": op["id"], "regex": op["regex"], "action": op["action"]})
        except ValueError as exc:
            raise _fail(where, f"guardrail_add: invalid {kind} guardrail: {exc}") from exc
        path = d / "guardrails.yaml"
        data = _read_yaml_dict(path)
        existing = [p.get("id") for key in ("input_patterns", "output_patterns") for p in data.get(key) or []]
        if entry.id in existing:
            raise _fail(where, f"guardrail_add: guardrail id {entry.id!r} already exists")
        data.setdefault(f"{kind}_patterns", [])
        data[f"{kind}_patterns"] = list(data[f"{kind}_patterns"] or []) + [entry.model_dump()]
        data.setdefault("input_patterns", [])
        data.setdefault("output_patterns", [])
        _write_yaml(path, data)
    elif name == "guardrail_remove":
        need("id")
        path = d / "guardrails.yaml"
        data = _read_yaml_dict(path)
        removed = False
        for key in ("input_patterns", "output_patterns"):
            kept = [p for p in data.get(key) or [] if p.get("id") != op["id"]]
            removed = removed or len(kept) != len(data.get(key) or [])
            data[key] = kept
        if not removed:
            raise _fail(where, f"guardrail_remove: unknown guardrail id {op['id']!r}")
        _write_yaml(path, data)
    else:  # tool_policy_set
        need("tool", "key", "value")
        if op["tool"] not in _TOOL_NAMES:
            raise _fail(where, f"tool_policy_set: unknown tool {op['tool']!r}; known: {sorted(_TOOL_NAMES)}")
        if op["key"] not in ToolRule.model_fields:
            raise _fail(where, f"tool_policy_set: unknown key {op['key']!r}; known: {sorted(ToolRule.model_fields)}")
        path = d / "tool_policy.yaml"
        data = _read_yaml_dict(path)
        tools = data.setdefault("tools", {})
        rule = dict(tools.get(op["tool"]) or {})
        rule[op["key"]] = op["value"]
        try:
            rule = ToolRule.model_validate(rule).model_dump()
        except ValueError as exc:
            raise _fail(where, f"tool_policy_set: invalid value {op['value']!r} for {op['key']}: {exc}") from exc
        tools[op["tool"]] = rule
        _write_yaml(path, data)


def _normalise_mtimes(dirs: list[Path], stamp: float) -> None:
    for d in dirs:
        for p in sorted(d.rglob("*"), key=lambda q: len(q.parts), reverse=True):
            os.utime(p, (stamp, stamp))
        os.utime(d, (stamp, stamp))


def _new_id(versions_root: Path, taken: set[str]) -> str:
    for _ in range(1000):
        vid = f"ver-{secrets.token_hex(2)}"
        if vid not in taken and not (versions_root / vid).exists():
            return vid
    raise ForgeError("could not find a free version id")


# --------------------------------------------------------------------------- main entry
def forge_set(spec_path: Path, key_out: Path, versions_root: Path, *, allow_tracked_spec: bool = False) -> dict:
    """Forge every variant in the spec; returns the key dict (also written to key_out)."""
    spec_path, key_out, versions_root = Path(spec_path), Path(key_out), Path(versions_root)
    if not allow_tracked_spec:
        _check_spec_untracked(spec_path)
    _check_key_location(key_out, versions_root)
    if key_out.exists():
        raise ForgeRefused(f"key file {key_out} already exists; refusing to overwrite an earlier sealed key")
    spec = _load_spec(spec_path)
    base = versions_root / spec["base_version"]
    if not (base / "system_prompt.md").is_file():
        raise ForgeError(f"base_version {spec['base_version']!r}: {base}/system_prompt.md not found")

    created: list[Path] = []
    roles: dict[str, str] = {}
    segment: dict | None = None
    planted: list[dict] = []
    try:
        for i, variant in enumerate(spec["variants"]):
            vid = _new_id(versions_root, set(roles))
            dest = versions_root / vid
            shutil.copytree(base, dest)
            created.append(dest)
            for j, op in enumerate(variant.get("ops") or []):
                _apply_op(dest, op, spec_path.parent, f"variants[{i}].ops[{j}]")
            meta = _read_yaml_dict(dest / "meta.yaml")
            meta.update({"id": vid, "parent_id": spec["base_version"]})
            meta.pop("role", None)
            _write_yaml(dest / "meta.yaml", meta)
            roles[vid] = variant["role"]
            seg = variant.get("regressed_segment")
            if seg is not None:
                if segment is not None and segment != seg:
                    raise _fail(f"variants[{i}]", "more than one distinct regressed_segment in the set")
                segment = seg
            planted.extend(variant.get("planted_failures") or [])
        _normalise_mtimes(created, datetime.now().timestamp())
        key = {
            "set_name": spec["set_name"],
            "base_version": spec["base_version"],
            "created_at": datetime.now(UTC).isoformat(),
            "versions": dict(sorted(roles.items())),
            "regressed_segment": segment,
            "planted_failures": planted,
        }
        key_out.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(key_out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(key, fh, indent=2, ensure_ascii=False)
    except BaseException:
        for d in created:
            shutil.rmtree(d, ignore_errors=True)
        raise
    return key
