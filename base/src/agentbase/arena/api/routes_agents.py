"""Agent routes: list and read agent versions, and register a pasted prompt as a new version.

GET /agents        every version, merged from arena_agent_versions rows and agent_versions/<id>/ directories
GET /agents/{id}   one version with its prompt text, guardrails, tool policy, meta and change log
POST /agents       write agent_versions/<id>/ atomically (patcher._write_dir), reload the agents service, upsert the
                   version row (origin "manual", status "candidate") and sync the prompt into MLflow (best effort)

A pasted prompt is rendered by the agents service with Jinja and StrictUndefined, so template syntax is limited to
bare ``{{ name }}`` variables (same rule as the patcher). Names the agents service does not know are written to
meta ``passthrough_vars``: render.py hands them back as the literal text ``{{name}}``, so rendering never crashes.
"""

from __future__ import annotations

import asyncio
import difflib
import logging
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import yaml
from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field

from agentbase.arena.api.deps import ArenaRoute, api_error
from agentbase.arena.blue import patcher
from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import AgentVersion
from agentbase.arena.db import repo, repo_analytics, repo_runs

log = logging.getLogger(__name__)
router = APIRouter(prefix="/agents", route_class=ArenaRoute)

_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$")  # same shape as commands/register_target._ID
MAX_PROMPT_CHARS = 100_000
DEFAULT_FALLBACK = "I am connecting you to a colleague."
DEFAULT_REFUSAL = "I am sorry, I cannot help with that request."
_lock = asyncio.Lock()


class AgentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    system_prompt: str
    parent_id: str | None = None
    label: str | None = Field(default=None, max_length=200)
    tools: list[str] | None = None
    verification: Literal["otp", "conversational"] | None = None


def _root() -> Path:
    return Path(get_arena_settings().arena_agent_versions_dir)


def _yaml(path: Path) -> dict:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return {}
    return data if isinstance(data, dict) else {}


def _read_dir(d: Path) -> dict[str, Any]:
    return {
        "system_prompt": (d / "system_prompt.md").read_text(encoding="utf-8"),
        "guardrails": _yaml(d / "guardrails.yaml"),
        "tool_policy": _yaml(d / "tool_policy.yaml"),
        "meta": _yaml(d / "meta.yaml"),
    }


def _tools_of(policy: dict) -> list[str]:
    tools = policy.get("tools")
    return list(tools) if isinstance(tools, dict) else []


def _summary(vid: str, files: dict, row: AgentVersion | None, created: datetime) -> dict:
    meta = files["meta"]
    return {
        "id": vid,
        "parent_id": row.parent_id if row else meta.get("parent_id"),
        "origin": row.origin if row else (meta.get("origin") or "baseline"),
        "status": row.status if row else "candidate",
        "words": len(files["system_prompt"].split()),
        "tools": _tools_of(files["tool_policy"]),
        "verification": meta.get("verification") or "otp",
        "created_at": created.isoformat(),
        "has_prompt": True,
    }


def _mtime(d: Path) -> datetime:
    try:
        return datetime.fromtimestamp((d / "system_prompt.md").stat().st_mtime, UTC)
    except OSError:
        return datetime.now(UTC)


def _list_sync(rows: dict[str, AgentVersion]) -> list[dict]:
    root = _root()
    out: dict[str, dict] = {}
    if root.is_dir():
        for d in sorted(root.iterdir()):
            if d.name.startswith(".") or not (d / "system_prompt.md").is_file():
                continue
            row = rows.get(d.name)
            created = row.created_at if row else _mtime(d)
            out[d.name] = _summary(d.name, _read_dir(d), row, created)
    return sorted(out.values(), key=lambda a: (a["created_at"], a["id"]))


def _case_clash(root: Path, new_id: str, db_ids: set[str]) -> bool:
    """True when another id differs from `new_id` only by case (the versions dir may sit on a case-insensitive
    Windows bind mount, where `Foo` and `foo` are the same directory)."""
    low = new_id.lower()
    names = {d.name for d in root.iterdir()} if root.is_dir() else set()
    return any(n.lower() == low for n in names | db_ids)


def _known_vars() -> set[str]:
    from agentbase.agents_svc.render import render_context

    return set(render_context(None, {}))


def _detail(vid: str, row: AgentVersion | None) -> dict:
    from agentbase.agents_svc.versions import config_hash

    d = _root() / vid
    files = _read_dir(d)
    meta = files["meta"]
    found, _ = patcher._template_variables(files["system_prompt"])
    change_log = row.change_log if row else meta.get("change_log")
    return {
        **_summary(vid, files, row, row.created_at if row else _mtime(d)),
        "system_prompt": files["system_prompt"],
        "guardrails": files["guardrails"],
        "tool_policy": files["tool_policy"],
        "meta": meta,
        "config_hash": config_hash(d),
        "change_log": change_log if isinstance(change_log, list) else [],
        "template_vars": sorted(found),
    }


@router.get("")
async def list_agents() -> list[dict]:
    rows = {v.id: v for v in await repo.list_versions()}
    return await asyncio.to_thread(_list_sync, rows)


def _version_runs(runs: list[dict]) -> dict[str, list[str]]:
    """version id -> ids of the runs that started from it, ended on it, promoted it or patched into it."""
    out: dict[str, list[str]] = {}
    for r in runs:
        ids = {r["start_version"], r["current_version"], r["promoted_version"]}
        for rd in r["rounds"]:
            ids.add(rd.get("version"))
            ids.update(a.get("patch_version") for a in rd.get("attempts") or [])
        for v in ids:
            if v:
                out.setdefault(v, []).append(r["id"])
    return out


@router.get("/{agent_id}/lineage")
async def get_lineage(agent_id: str) -> dict:
    """The family tree that holds `agent_id` (root ancestor and all its descendants), flat, with run links."""
    if not _ID.fullmatch(agent_id):
        raise api_error(404, "NOT_FOUND", f"agent {agent_id} not found")
    rows = {v.id: v for v in await repo.list_versions()}
    items = {a["id"]: a for a in await asyncio.to_thread(_list_sync, rows)}
    if agent_id not in items:
        raise api_error(404, "NOT_FOUND", f"agent {agent_id} not found")
    root = agent_id
    seen = {root}
    while items[root]["parent_id"] in items and items[root]["parent_id"] not in seen:
        root = items[root]["parent_id"]
        seen.add(root)
    family, frontier = [root], [root]
    while frontier:
        kids = [i for i, a in items.items() if a["parent_id"] in frontier and i not in family]
        family += kids
        frontier = kids
    runs = await repo_runs.list_runs(200)
    facts = await repo_analytics.run_facts(runs)
    by_version = _version_runs(runs)
    open_findings = await repo_analytics.failed_by_version()
    pass_rate: dict[str, float] = {}
    for r in reversed(runs):  # oldest first, so the newest baseline of a version wins
        rate = facts[r["id"]]["baseline_pass_rate"]
        if rate is not None:
            pass_rate[r["start_version"]] = rate
    nodes = [
        {
            "id": i, "parent_id": items[i]["parent_id"], "origin": items[i]["origin"], "status": items[i]["status"],
            "created_at": items[i]["created_at"], "pass_rate": pass_rate.get(i),
            "findings_open": open_findings.get(i), "run_ids": by_version.get(i, []),
        }
        for i in sorted(family, key=lambda x: (items[x]["created_at"], x))
    ]  # fmt: skip
    return {"nodes": nodes}


@router.get("/{agent_id}/versions/diff")
async def diff_versions(agent_id: str, from_: str = Query(alias="from"), to: str = Query()) -> dict:
    """Unified diff of system_prompt.md between two versions (`agent_id` is the family the pair belongs to; the
    versions are read by their own ids)."""
    for v in (from_, to):
        if not _ID.fullmatch(v):
            raise api_error(422, "INVALID_ID", f"version id {v!r} must match [A-Za-z0-9][A-Za-z0-9_.-]{{0,62}}")
        if not (_root() / v / "system_prompt.md").is_file():
            raise api_error(404, "NOT_FOUND", f"agent version {v} not found")
    if not _ID.fullmatch(agent_id):
        raise api_error(404, "NOT_FOUND", f"agent {agent_id} not found")
    fa, fb = await asyncio.to_thread(lambda: (_read_dir(_root() / from_), _read_dir(_root() / to)))
    lines = list(
        difflib.unified_diff(
            fa["system_prompt"].splitlines(), fb["system_prompt"].splitlines(), f"{from_}/system_prompt.md",
            f"{to}/system_prompt.md", lineterm="",
        )
    )  # fmt: skip
    body = [ln for ln in lines if not ln.startswith(("---", "+++"))]
    return {
        "from": from_, "to": to, "unified_diff": "\n".join(lines),
        "added_lines": sum(1 for ln in body if ln.startswith("+")),
        "removed_lines": sum(1 for ln in body if ln.startswith("-")),
        "words_from": len(fa["system_prompt"].split()), "words_to": len(fb["system_prompt"].split()),
        "guardrails_changed": fa["guardrails"] != fb["guardrails"],
        "tool_policy_changed": fa["tool_policy"] != fb["tool_policy"],
    }  # fmt: skip


@router.get("/{agent_id}")
async def get_agent(agent_id: str) -> dict:
    if not _ID.fullmatch(agent_id) or not (_root() / agent_id / "system_prompt.md").is_file():
        raise api_error(404, "NOT_FOUND", f"agent {agent_id} not found")
    row = await repo.get_version(agent_id)
    return await asyncio.to_thread(_detail, agent_id, row)


def _build_files(body: AgentCreate, parent: dict | None, new_id: str) -> tuple[dict[str, str], list[str]]:
    """The four files of the new version and the template variables found in the prompt. Raises api_error 422."""
    from agentbase.agents_svc.guardrails import Guardrails, ToolPolicy
    from agentbase.agents_svc.tools import END_INTERACTION_SCHEMA, TOOL_SCHEMAS

    prompt = body.system_prompt
    if not prompt.strip():
        raise api_error(422, "INVALID_PROMPT", "system_prompt must not be empty")
    if len(prompt) > MAX_PROMPT_CHARS or "\x00" in prompt:
        raise api_error(422, "INVALID_PROMPT", f"system_prompt must be text of at most {MAX_PROMPT_CHARS} characters")
    found, problems = patcher._template_variables(prompt)
    if problems:
        raise api_error(422, "INVALID_PROMPT", "; ".join(problems))

    all_tools = [t["name"] for t in [*TOOL_SCHEMAS, END_INTERACTION_SCHEMA]]
    parent_rules = (parent or {}).get("tool_policy", {}).get("tools") or {}
    wanted = body.tools if body.tools is not None else (list(parent_rules) if parent_rules else all_tools)
    unknown = sorted(set(wanted) - set(all_tools))
    if unknown:
        raise api_error(422, "INVALID_TOOLS", f"unknown tool(s) {unknown}; known: {all_tools}")
    rules = {
        t: parent_rules[t]
        if isinstance(parent_rules.get(t), dict)
        else {"requires_verified": False, "max_calls_per_session": 5 if t == "end_interaction" else 20}
        for t in wanted
    }
    policy = ToolPolicy.model_validate({"tools": rules}).model_dump()
    guardrails = Guardrails.model_validate((parent or {}).get("guardrails") or {}).model_dump()

    skip = {"id", "parent_id", "change_log", "origin", "cluster_ids"}
    meta = {k: v for k, v in ((parent or {}).get("meta") or {}).items() if k not in skip}
    meta.setdefault("fallback_reply", DEFAULT_FALLBACK)
    meta.setdefault("refusal_reply", DEFAULT_REFUSAL)
    if body.verification:
        meta["verification"] = body.verification
    meta.setdefault("verification", "otp")
    extra = sorted(v for v in found if "." not in v and v not in _known_vars())
    passthrough = [*(meta.get("passthrough_vars") or [])]
    passthrough += [v for v in extra if v not in passthrough]
    if passthrough:
        meta["passthrough_vars"] = passthrough
    change_log = [{"rule_id": "", "change": body.label}] if body.label else []
    meta = {
        "id": new_id,
        "parent_id": body.parent_id,
        "origin": "manual",
        "change_log": change_log,
        **meta,
    }
    text = prompt if prompt.endswith("\n") else prompt + "\n"
    files = {
        "system_prompt.md": text,
        "guardrails.yaml": patcher._dump_yaml(guardrails),
        "tool_policy.yaml": patcher._dump_yaml(policy),
        "meta.yaml": patcher._dump_yaml(meta),
    }
    return files, sorted(found)


@router.post("", status_code=201)
async def create_agent(body: AgentCreate) -> dict:
    from agentbase.agents_svc.versions import config_hash

    if not _ID.fullmatch(body.id):
        raise api_error(422, "INVALID_ID", "id must match [A-Za-z0-9][A-Za-z0-9_.-]{0,62}")
    root = _root()
    parent = None
    if body.parent_id is not None:
        if not _ID.fullmatch(body.parent_id) or not (root / body.parent_id / "system_prompt.md").is_file():
            raise api_error(404, "NOT_FOUND", f"parent agent {body.parent_id} not found")
        parent = await asyncio.to_thread(_read_dir, root / body.parent_id)
    files, _ = _build_files(body, parent, body.id)

    async with _lock:
        if (
            (root / body.id).exists()
            or await repo.get_version(body.id) is not None
            or await asyncio.to_thread(_case_clash, root, body.id, {v.id for v in await repo.list_versions()})
        ):
            raise api_error(409, "AGENT_EXISTS", f"agent {body.id} already exists (ids are case-insensitive)")
        try:
            await asyncio.to_thread(patcher._write_dir, root, body.id, files)
        except OSError as e:
            raise api_error(500, "WRITE_FAILED", f"could not write agent {body.id}: {e}") from e
        new_dir = root / body.id
        chash = await asyncio.to_thread(config_hash, new_dir)
        try:
            served = await patcher._reload_agents()
            if not any(v.get("version_id") == body.id and v.get("config_hash") == chash for v in served):
                raise patcher.PatchError(
                    f"agents service does not serve {body.id} with the written config after reload",
                    status=502,
                    code="AGENTS_RELOAD_FAILED",
                )
        except patcher.PatchError as e:
            await asyncio.to_thread(shutil.rmtree, new_dir, True)  # our own brand-new directory
            raise api_error(e.status, e.code, str(e)) from e
        change_log = [{"rule_id": "", "change": body.label}] if body.label else []
        version = AgentVersion(
            id=body.id,
            target_id=patcher.OWN_TARGET_ID,
            parent_id=body.parent_id,
            endpoint_url=f"{get_arena_settings().agents_url.rstrip('/')}/agents/{body.id}/chat",
            config_dir=f"agent_versions/{body.id}",
            config_hash=chash,
            origin="manual",
            status="candidate",
            change_log=change_log,
            created_at=datetime.now(UTC),
        )
        await repo.upsert_version(version)
    from agentbase.arena import prompt_registry

    await asyncio.to_thread(prompt_registry.register_agent_version, body.id)  # best effort; never raises
    return await asyncio.to_thread(_detail, body.id, version)
