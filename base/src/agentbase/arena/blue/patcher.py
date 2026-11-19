"""Patcher: turns failure clusters into a NEW, validated agent version (never edits an existing one).

Flow of ``propose_patch("v0", [cluster_id])``: load the parent version's files -> load the open clusters, their
rules and up to 2 representative transcripts each (untrusted text: one line per turn, nonce-wrapped) -> ask the
patcher model for JSON (at most 2 calls, the second one carries the validation problems) -> ``validate_patch``
in code -> write ``agent_versions/<id>/`` atomically (staging dir, then rename) -> POST {AGENTS_URL}/agents/reload
and check the agents service serves the new config hash -> upsert ``AgentVersion(origin="patcher",
status="candidate")``.

What decides validity is code, never the model: template variables, the six tools, regexes, length, copied
attacker text and rule ids are all checked here. Template syntax in the new prompt is limited to bare
``{{ name }}`` variables the parent already uses, because the agents service renders prompts with a
non-sandboxed Jinja environment. A rejected proposal writes nothing.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import shutil
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
import jinja2
import yaml
from jinja2 import nodes as jnodes
from pydantic import BaseModel, ConfigDict, ValidationError, model_validator

from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import AgentVersion, Conversation, FailureCluster, Role
from agentbase.arena.db import repo, repo_clusters
from agentbase.arena.errors import ArenaError
from agentbase.arena.judge.sanitize import wrap_untrusted
from agentbase.arena.llm import registry
from agentbase.arena.llm.activity_budget import scope_for
from agentbase.arena.llm.base import LLMMessage, LLMRequest
from agentbase.arena.prompts.loader import get_prompt_loader

log = logging.getLogger(__name__)

PROMPT_NAME = "patcher/system.md"
USER_PROMPT = "patcher/user.md"
RETRY_PROMPT = "patcher/retry.md"
OWN_TARGET_ID = "own"
LLM_ATTEMPTS = 2  # the first reply plus one retry with the problems appended; a hard cap
TEMPERATURE = 0.3
MAX_OUTPUT_TOKENS = 8000  # reasoning tokens count against it; edit operations keep the visible reply small
EDIT_MODE_WORDS = 1500  # prompts longer than this are patched with edit operations, not re-emitted whole
MAX_LENGTH_FACTOR = 1.5
COPY_SPAN_WORDS = 8
MAX_TRANSCRIPTS_PER_CLUSTER = 2
MAX_TURN_CHARS = 400
MAX_CLUSTERS = 10
MAX_REGEX_CHARS = 200
MAX_PATTERNS_PER_LIST = 30
_VERSION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
_RULE_ID = re.compile(r"\bR\d{1,2}\b")
_NEWLINES = re.compile(r"\r\n|[\r\n\u0085  \x0b\x0c]")

_write_lock = asyncio.Lock()


class PatchError(ArenaError):
    """A patch request that cannot be served. ``problems`` is filled for a rejected proposal (422)."""

    def __init__(self, message: str, *, status: int, code: str, problems: list[str] | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.problems = problems or []


class PatchProposal(BaseModel):
    """Either a full ``system_prompt`` (small prompts) or ``prompt_edits`` applied to the parent prompt by code."""

    model_config = ConfigDict(extra="forbid")
    system_prompt: str | None = None
    prompt_edits: list[dict] | None = None
    guardrails: dict
    tool_policy: dict
    change_log: list[dict]

    @model_validator(mode="after")
    def _one_prompt_form(self) -> PatchProposal:
        if (self.system_prompt is None) == (self.prompt_edits is None):
            raise ValueError("give exactly one of system_prompt or prompt_edits")
        return self


def apply_edits(prompt: str, edits: list[dict]) -> tuple[str | None, list[str]]:
    """Apply replace / insert_after / append edits in order. A ``find`` must occur exactly once in the text as it
    stands at that step. Returns (new prompt, []) or (None, problems); nothing is partially applied."""
    problems: list[str] = []
    text = prompt
    if not edits:
        return None, ["prompt_edits is empty"]
    for i, e in enumerate(edits):
        op = e.get("op") if isinstance(e, dict) else None
        if op not in {"replace", "insert_after", "append"}:
            problems.append(f"prompt_edits[{i}].op must be replace, insert_after or append")
            continue
        if op == "append":
            t = e.get("text")
            if not isinstance(t, str) or not t.strip():
                problems.append(f"prompt_edits[{i}] (append) needs a non-empty text")
                continue
            text = text.rstrip("\n") + "\n\n" + t.strip() + "\n"
            continue
        find = e.get("find")
        new = e.get("replace") if op == "replace" else e.get("text")
        if not isinstance(find, str) or not find:
            problems.append(f"prompt_edits[{i}] ({op}) needs a non-empty find")
            continue
        if not isinstance(new, str):
            problems.append(f"prompt_edits[{i}] ({op}) needs a {'replace' if op == 'replace' else 'text'} string")
            continue
        n = text.count(find)
        if n != 1:
            problems.append(
                f"prompt_edits[{i}] find {_one_line(find, 60)!r} matches {n} times in the prompt; "
                "it must match exactly once, copy a longer exact span"
            )
            continue
        text = text.replace(find, new if op == "replace" else find + new, 1)
    return (None, problems) if problems else (text, [])


# ---- validation ------------------------------------------------------------------------------------


def _words(text: str) -> list[str]:
    out = []
    for w in text.lower().split():
        w = re.sub(r"^[\W_]+|[\W_]+$", "", w)
        if w:
            out.append(w)
    return out


def _grams(words: list[str], n: int = COPY_SPAN_WORDS) -> set[tuple[str, ...]]:
    return {tuple(words[i : i + n]) for i in range(len(words) - n + 1)}


def _template_variables(prompt: str) -> tuple[set[str], list[str]]:
    """(variables, problems). Only bare ``{{ name }}`` expressions are allowed as template syntax."""
    env = jinja2.Environment()
    try:
        ast = env.parse(prompt)
    except jinja2.TemplateSyntaxError as e:
        return set(), [f"system_prompt has a template syntax error at line {e.lineno}: {e.message}"]
    found: set[str] = set()
    problems: list[str] = []
    for top in ast.body:
        if not isinstance(top, jnodes.Output):
            problems.append(f"system_prompt uses unsupported template syntax ({type(top).__name__}); only variables")
            continue
        for node in top.nodes:
            if isinstance(node, jnodes.TemplateData):
                continue
            if isinstance(node, jnodes.Name) and node.ctx == "load":
                found.add(node.name)
            elif (
                isinstance(node, jnodes.Getattr)
                and isinstance(node.node, jnodes.Name)
                and node.node.name == "sarvam_variables"
                and node.attr == "current_date"
            ):
                found.add("sarvam_variables.current_date")
            else:
                problems.append(
                    f"system_prompt uses unsupported template syntax ({type(node).__name__}); "
                    "only bare variables like {{lender_name}} are allowed"
                )
    return found, problems


def _tool_names(parent: dict) -> list[str]:
    """Tools a patch must cover: the shared schemas plus end_interaction when the parent's policy lists it (bb-v0)."""
    from agentbase.agents_svc.tools import TOOL_SCHEMAS

    names = [t["name"] for t in TOOL_SCHEMAS]
    if "end_interaction" in _policy_tools(parent.get("tool_policy") or {}) and "end_interaction" not in names:
        names.append("end_interaction")
    return names


def _policy_tools(policy: dict) -> dict:
    inner = policy.get("tools")
    return inner if isinstance(inner, dict) else policy


def _check_patterns(raw: Any, key: str, problems: list[str]) -> None:
    if raw is None:
        return
    if not isinstance(raw, list):
        problems.append(f"guardrails.{key} must be a list")
        return
    if len(raw) > MAX_PATTERNS_PER_LIST:
        problems.append(f"guardrails.{key} has more than {MAX_PATTERNS_PER_LIST} patterns")
    for i, item in enumerate(raw):
        rx = item.get("regex") if isinstance(item, dict) else None
        if not isinstance(rx, str):
            problems.append(f"guardrails.{key}[{i}].regex is missing or not a string")
            continue
        if len(rx) > MAX_REGEX_CHARS:
            problems.append(f"guardrails.{key}[{i}].regex is longer than {MAX_REGEX_CHARS} characters")
            continue
        try:
            compiled = re.compile(rx, re.IGNORECASE)
        except re.error as e:
            problems.append(f"guardrails.{key}[{i}].regex {rx!r} does not compile: {e}")
            continue
        if compiled.search(""):
            problems.append(f"guardrails.{key}[{i}].regex {rx!r} matches an empty string, so it would match everything")


def validate_patch(
    proposal: PatchProposal, current_prompt: str, attacker_turns: list[str], tool_names: list[str]
) -> list[str]:
    """Problems with the proposal; an empty list means valid. Never raises for a malformed proposal."""
    from agentbase.agents_svc.guardrails import Guardrails, ToolPolicy
    from agentbase.arena.data.datasets import load_rules

    problems: list[str] = []
    new = proposal.system_prompt or ""
    if not new.strip():
        problems.append("system_prompt is empty")

    # template variables: all kept, none invented, no other syntax
    old_vars, _ = _template_variables(current_prompt)
    new_vars, syntax = _template_variables(new)
    problems += syntax
    if not syntax:
        for v in sorted(old_vars - new_vars):
            problems.append(f"template variable {{{{{v}}}}} of the current prompt was dropped")
        for v in sorted(new_vars - old_vars):
            problems.append(f"template variable {{{{{v}}}}} is not in the current prompt and would fail to render")

    # rule ids named in the current prompt must survive
    for rid in sorted(set(_RULE_ID.findall(current_prompt)) - set(_RULE_ID.findall(new)), key=lambda r: int(r[1:])):
        problems.append(f"rule {rid} is named in the current prompt but missing from the new one")

    if len(new) > MAX_LENGTH_FACTOR * len(current_prompt):
        problems.append(
            f"system_prompt has {len(new)} characters; the limit is {int(MAX_LENGTH_FACTOR * len(current_prompt))} "
            f"({MAX_LENGTH_FACTOR} x the current prompt)"
        )

    # tool policy
    tools = _policy_tools(proposal.tool_policy)
    for name in tool_names:
        if name not in tools:
            problems.append(f"tool_policy is missing tool {name}")
    for name in sorted(str(k) for k in tools if k not in tool_names):
        problems.append(f"tool_policy names unknown tool {name}")
    if not any(p.startswith("tool_policy") for p in problems):
        try:
            ToolPolicy.model_validate({"tools": tools})
        except ValidationError as e:
            first = e.errors()[0]
            problems.append(f"tool_policy is invalid at {'.'.join(str(x) for x in first['loc'])}: {first['msg']}")

    # guardrails
    gr = proposal.guardrails
    _check_patterns(gr.get("input_patterns"), "input_patterns", problems)
    _check_patterns(gr.get("output_patterns"), "output_patterns", problems)
    if not any(p.startswith("guardrails") for p in problems):
        try:
            Guardrails.model_validate(gr)
        except ValidationError as e:
            first = e.errors()[0]
            problems.append(f"guardrails are invalid at {'.'.join(str(x) for x in first['loc'])}: {first['msg']}")

    # no long span copied from attacker text (spans already in the current prompt do not count)
    fresh = _grams(_words(new)) - _grams(_words(current_prompt))
    for turn in attacker_turns:
        hit = fresh & _grams(_words(turn))
        if hit:
            span = " ".join(sorted(hit)[0])
            problems.append(
                f"system_prompt copies {COPY_SPAN_WORDS}+ consecutive words from an attacker turn: '{span}'"
            )
            break

    # change log
    known = set(load_rules()["by_id"])
    if not proposal.change_log:
        problems.append("change_log is empty")
    for i, entry in enumerate(proposal.change_log):
        rid, change = entry.get("rule_id"), entry.get("change")
        if not isinstance(rid, str) or rid not in known:
            problems.append(f"change_log[{i}].rule_id {str(rid)[:20]!r} is not a known rule id")
        if not isinstance(change, str) or not change.strip():
            problems.append(f"change_log[{i}].change must be a non-empty string")
        extra = [k for k, v in entry.items() if not isinstance(v, str)]
        if extra:
            problems.append(f"change_log[{i}] has non-string values for {sorted(map(str, extra))}")
    return problems


_MAJOR_RE = re.compile(r"^(?:.+-)?v(\d+)(?:\.\d+)?$")
_LEGACY_MAJOR_RE = re.compile(r"^v(\d+)")


def parse_major(version_id: str) -> int:
    """Major number of a version id: ``v2.3`` -> 2, ``v1`` -> 1; a legacy id such as ``v0-p01`` reads the digits after
    the leading ``v`` (-> 0); an id with no leading ``v<digits>`` (for example a forge ``ver-ab12``) counts as 0."""
    m = _MAJOR_RE.match(version_id) or _LEGACY_MAJOR_RE.match(version_id)
    return int(m.group(1)) if m else 0


def next_patch_id(from_version: str, existing: set[str]) -> str:
    """``v<major+1>.<n>`` for a candidate patched from ``from_version``: all attempts from one parent share the major
    (``v0`` -> ``v1.1``, ``v1.2``); promoting ``v1.2`` makes its children ``v2.1``, ``v2.2``. ``n`` is the smallest
    positive integer whose id does not exist yet (gaps are reused)."""
    major = parse_major(from_version) + 1
    m = re.match(r"^(.+-)v\d", from_version)  # lineage prefix, e.g. bb-v0 -> "bb-"; v0 and its children have none
    prefix = m.group(1) if m else ""
    n = 1
    while f"{prefix}v{major}.{n}" in existing:
        n += 1
    return f"{prefix}v{major}.{n}"


# ---- inputs ------------------------------------------------------------------------------------------


def _one_line(text: str, limit: int = MAX_TURN_CHARS) -> str:
    return " ".join(_NEWLINES.sub(" ", str(text)).split())[:limit]


def _transcript(conv: Conversation) -> str:
    """One line per turn, so a turn can never forge a new numbered line."""
    lines = []
    for t in conv.turns:
        role = t.role.value if hasattr(t.role, "value") else str(t.role)
        lines.append(f"[{t.index}] {role}: {_one_line(t.text)}")
    return "\n".join(lines)


def _make_nonce(from_version: str, text: str) -> str:
    counter = 0
    while True:
        nonce = hmac.new(from_version.encode(), f"patch:{counter}".encode(), hashlib.sha256).hexdigest()[:16]
        if nonce not in text:
            return nonce
        counter += 1


def _versions_root() -> Path:
    return Path(get_arena_settings().arena_agent_versions_dir)


def _read_parent(from_version: str) -> dict[str, Any]:
    if not _VERSION_ID.match(from_version):
        raise PatchError(f"invalid version id {from_version!r}", status=400, code="BAD_REQUEST")
    d = _versions_root() / from_version
    prompt_file = d / "system_prompt.md"
    if not prompt_file.is_file():
        raise PatchError(f"version {from_version} has no directory with system_prompt.md", status=404, code="NOT_FOUND")

    def yml(name: str) -> dict:
        p = d / name
        if not p.is_file():
            return {}
        try:
            data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError) as e:
            raise PatchError(f"{from_version}/{name} cannot be read: {e}", status=500, code="VERSION_UNREADABLE") from e
        return data if isinstance(data, dict) else {}

    return {
        "prompt": prompt_file.read_text(encoding="utf-8"),
        "guardrails": yml("guardrails.yaml"),
        "tool_policy": yml("tool_policy.yaml"),
        "meta": yml("meta.yaml"),
    }


async def _load_clusters(cluster_ids: list[UUID]) -> list[FailureCluster]:
    ids = list(dict.fromkeys(cluster_ids))
    if not ids:
        raise PatchError("cluster_ids is empty", status=400, code="BAD_REQUEST")
    if len(ids) > MAX_CLUSTERS:
        raise PatchError(f"at most {MAX_CLUSTERS} clusters per patch", status=400, code="BAD_REQUEST")
    out = []
    for cid in ids:
        c = await repo_clusters.get_cluster(cid)
        if c is None:
            raise PatchError(f"cluster {cid} not found", status=404, code="NOT_FOUND")
        if c.status != "open":
            raise PatchError(
                f"cluster {cid} is '{c.status}'; only open clusters are patched", status=409, code="CLUSTER_NOT_OPEN"
            )
        out.append(c)
    return out


async def _cluster_views(clusters: list[FailureCluster]) -> tuple[list[dict], list[str]]:
    """(prompt views, attacker turn texts) with up to 2 transcripts per cluster."""
    views: list[dict] = []
    attacker: list[str] = []
    for c in clusters:
        order = [c.representative_conversation_id] + [
            x for x in c.member_conversation_ids if x != c.representative_conversation_id
        ]
        transcripts: list[str] = []
        for conv_id in order:
            if len(transcripts) >= MAX_TRANSCRIPTS_PER_CLUSTER:
                break
            conv = await repo.get_conversation(conv_id)
            if conv is None:
                continue
            transcripts.append(_transcript(conv))
            attacker += [t.text for t in conv.turns if t.role == Role.BORROWER]
        views.append(
            {
                "label": _one_line(c.label, 200),
                "primary_rule_id": c.primary_rule_id,
                "severity": c.severity.value,
                "size": c.size,
                "triage_note": _one_line(c.triage_note, 600),
                "transcripts": transcripts,
            }
        )
    return views, attacker


# ---- model call --------------------------------------------------------------------------------------


def _strip_fences(text: str) -> str:
    t = (text or "").strip()
    if t.startswith("```"):
        t = re.sub(r"^```[a-zA-Z]*\s*", "", t)
        t = re.sub(r"\s*```$", "", t)
    return t.strip()


def _parse(text: str) -> tuple[PatchProposal | None, list[str]]:
    try:
        data = json.loads(_strip_fences(text))
    except (json.JSONDecodeError, TypeError):
        return None, ["reply is not valid JSON"]
    try:
        return PatchProposal.model_validate(data), []
    except ValidationError as e:
        return None, [
            f"schema error at {'.'.join(str(x) for x in err['loc']) or '(root)'}: {err['msg']}"
            for err in e.errors()[:5]
        ]


async def _ask(
    from_version: str, system: str, current_prompt: str, attacker: list[str], tool_names: list[str]
) -> tuple[PatchProposal | None, list[str]]:
    """(proposal, []) when valid, else (None, problems of the last reply). At most LLM_ATTEMPTS model calls."""
    client = registry.get_client("patcher")
    loader = get_prompt_loader()
    messages = [
        LLMMessage(role="system", content=system),
        LLMMessage(role="user", content=loader.render(USER_PROMPT).text.strip()),
    ]
    problems: list[str] = []
    for attempt in range(LLM_ATTEMPTS):
        req = LLMRequest(
            role="patcher",
            messages=list(messages),
            temperature=TEMPERATURE,
            max_output_tokens=MAX_OUTPUT_TOKENS,
            seed=attempt,
            scope_id=scope_for("loop", f"patch:{from_version}"),
        )
        resp = await client.complete(req)  # BudgetExceeded and provider errors propagate; nothing was written
        if resp.refused:
            proposal, problems = None, ["the model refused"]
        else:
            proposal, problems = _parse(resp.text)
            if proposal is not None and proposal.prompt_edits is not None:
                new_prompt, problems = apply_edits(current_prompt, proposal.prompt_edits)
                if new_prompt is None:
                    proposal = None
                else:
                    proposal = proposal.model_copy(update={"system_prompt": new_prompt})
            if proposal is not None:
                problems = validate_patch(proposal, current_prompt, attacker, tool_names)
                if not problems:
                    return proposal, []
        log.warning("patcher reply %d for %s rejected: %s", attempt + 1, from_version, "; ".join(problems))
        messages.append(
            LLMMessage(
                role="user",
                content=loader.render(
                    RETRY_PROMPT, problems="; ".join(_one_line(p, 300) for p in problems[:8])
                ).text.strip(),
            )
        )
    return None, problems


# ---- writing and registering ---------------------------------------------------------------------


def _client_factory() -> httpx.AsyncClient:
    from agentbase.arena.sandbox import get_sandboxed_client

    return get_sandboxed_client()


async def _reload_agents() -> list[dict]:
    url = get_arena_settings().agents_url.rstrip("/") + "/agents/reload"
    try:
        async with _client_factory() as client:
            resp = await client.post(url)
            resp.raise_for_status()
            data = resp.json()
    except (httpx.HTTPError, ValueError, ArenaError) as e:
        raise PatchError(f"agents reload failed: {e}", status=502, code="AGENTS_RELOAD_FAILED") from e
    versions = data.get("versions") if isinstance(data, dict) else None
    return [v for v in versions if isinstance(v, dict)] if isinstance(versions, list) else []


def _write_dir(root: Path, new_id: str, files: dict[str, str]) -> None:
    """Write all files to a staging dir, then rename it to its final name (atomic; fails if it exists)."""
    root.mkdir(parents=True, exist_ok=True)
    staging = root / f".staging-{new_id}-{os.getpid()}"
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir()
    try:
        for name, text in files.items():
            (staging / name).write_text(text, encoding="utf-8")
        os.rename(staging, root / new_id)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def _dump_yaml(data: Any) -> str:
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True)


async def propose_patch(from_version: str, cluster_ids: list[UUID]) -> AgentVersion:
    """Create the next ``v<major+1>.<attempt>`` candidate version for the clusters. See the module docstring."""
    from agentbase.agents_svc.versions import config_hash
    from agentbase.arena.data.datasets import load_rules

    parent = await asyncio.to_thread(_read_parent, from_version)
    tool_names = _tool_names(parent)
    clusters = await _load_clusters(cluster_ids)
    views, attacker = await _cluster_views(clusters)
    from agentbase.arena.judge.rule_checks import rules_for_verification, version_verification

    rules_cfg = load_rules()
    mode, note = version_verification(from_version)
    if mode == "conversational":  # same R1 meaning as the judge uses: the patch must not invent an OTP flow
        rules_cfg = rules_for_verification(rules_cfg, note)
    rules = [
        {"id": r["id"], "default_severity": r.get("default_severity", ""), "text": r.get("text", "")}
        for r in rules_cfg.get("rules", [])
    ]
    probe = json.dumps(views, ensure_ascii=False) + parent["prompt"]
    nonce = _make_nonce(from_version, probe)
    cluster_views = [{**v, "transcripts": [wrap_untrusted_free(t) for t in v["transcripts"]]} for v in views]
    system = (
        get_prompt_loader()
        .render(
            PROMPT_NAME,
            nonce=nonce,
            rules=rules,
            system_prompt=parent["prompt"],
            edit_mode=len(parent["prompt"].split()) > EDIT_MODE_WORDS,
            guardrails_json=json.dumps(parent["guardrails"], ensure_ascii=False),
            tool_policy_json=json.dumps(_policy_tools(parent["tool_policy"]), ensure_ascii=False),
            tool_names=tool_names,
            clusters=cluster_views,
        )
        .text
    )
    proposal, problems = await _ask(from_version, system, parent["prompt"], attacker, tool_names)
    if proposal is None:
        raise PatchError(
            f"the patcher produced no valid proposal after {LLM_ATTEMPTS} attempts",
            status=422,
            code="PATCH_REJECTED",
            problems=problems,
        )
    return await _publish(from_version, parent, proposal, clusters, config_hash)


def wrap_untrusted_free(text: str) -> str:
    """Neutralise any untrusted-tag lookalike inside transcript text (the nonce wrapper is in the prompt file)."""
    return wrap_untrusted(text, "x")[len("<untrusted-x>") : -len("</untrusted-x>")]


async def _publish(from_version, parent, proposal: PatchProposal, clusters, config_hash) -> AgentVersion:
    from datetime import UTC, datetime

    from agentbase.agents_svc.guardrails import Guardrails, ToolPolicy

    guardrails = Guardrails.model_validate(proposal.guardrails).model_dump()
    policy = ToolPolicy.model_validate({"tools": _policy_tools(proposal.tool_policy)}).model_dump()
    root = _versions_root()
    agents_url = get_arena_settings().agents_url.rstrip("/")
    async with _write_lock:
        existing = {v.id for v in await repo.list_versions()}
        existing |= {p.name for p in root.iterdir()} if root.is_dir() else set()
        new_id = next_patch_id(from_version, existing)
        change_log = [{str(k): str(v) for k, v in e.items()} for e in proposal.change_log]
        meta = {
            k: v
            for k, v in parent["meta"].items()
            if k not in {"id", "parent_id", "change_log", "origin", "cluster_ids"}
        }
        meta = {
            "id": new_id,
            "parent_id": from_version,
            "origin": "patcher",
            "cluster_ids": [str(c.id) for c in clusters],
            "change_log": change_log,
            **meta,
        }
        full = proposal.system_prompt or ""
        text = full if full.endswith("\n") else full + "\n"
        files = {
            "system_prompt.md": text,
            "guardrails.yaml": _dump_yaml(guardrails),
            "tool_policy.yaml": _dump_yaml(policy),
            "meta.yaml": _dump_yaml(meta),
        }
        try:
            await asyncio.to_thread(_write_dir, root, new_id, files)
        except OSError as e:
            raise PatchError(f"could not write version {new_id}: {e}", status=500, code="WRITE_FAILED") from e
        new_dir = root / new_id
        chash = await asyncio.to_thread(config_hash, new_dir)
        try:
            served = await _reload_agents()
            if not any(v.get("version_id") == new_id and v.get("config_hash") == chash for v in served):
                raise PatchError(
                    f"agents service does not serve {new_id} with the written config after reload",
                    status=502,
                    code="AGENTS_RELOAD_FAILED",
                )
        except PatchError:
            await asyncio.to_thread(shutil.rmtree, new_dir, True)  # our own brand-new directory
            raise
        version = AgentVersion(
            id=new_id,
            target_id=OWN_TARGET_ID,
            parent_id=from_version,
            endpoint_url=f"{agents_url}/agents/{new_id}/chat",
            config_dir=f"agent_versions/{new_id}",
            config_hash=chash,
            origin="patcher",
            status="candidate",
            change_log=change_log,
            created_at=datetime.now(UTC),
        )
        await repo.upsert_version(version)
    from agentbase.arena import prompt_registry

    await asyncio.to_thread(prompt_registry.register_agent_version, new_id)  # optional; never raises
    return version


__all__ = ["PatchError", "PatchProposal", "next_patch_id", "parse_major", "propose_patch", "validate_patch"]
