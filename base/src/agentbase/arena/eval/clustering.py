"""Eval failure clustering: group the CANDIDATE's failed conversations of one eval run into clusters.

Flow of `cluster_eval_failures(eval_run_id)` (real values):
  1. take the run's eval items whose candidate conversation has `candidate_passed is False` (baseline failures
     are never clustered: they are the old behaviour, not something the new version introduced);
  2. for each item load the candidate conversation and the verdict stored under the run's judge config hash;
     an item with no usable verdict or no violated rule is skipped (and logged);
  3. primary rule, failure text, vectorisation and grouping are the red-team ones (`verify.dedupe`): different
     rules never merge; method "embedding" or "tfidf" is stored on every cluster;
  4. cluster id = uuid5("eval|<eval_run_id>|<rule>|<first item_id>") with members ordered by item_id, so a rerun
     keeps ids, status, label and triage note; stale OPEN clusters of the run are removed, fixed/wontfix stay;
  5. label = "<rule_id> <persona_id>", triage_note = "", severity = the primary rule's severity (max over
     members), representative = the first member's candidate conversation.

`write_triage(cluster)` asks the judge-role model for {"label","triage_note","suspected_cause"} about up to 3
nonce-wrapped transcripts (versions, ids and hosts redacted). Output is validated; two invalid answers fail
closed to label "<rule_id> cluster" and note "needs_review". It writes only label and triage_note of the cluster
row: never a verdict, a severity or a status. `suspected_cause` is validated but has no column, so it is only
logged.

`after_run(eval_run_id)` does both for a finished run; `install_hook()` registers it on
`sequential.AFTER_RUN` when that list exists (it does not yet; WP-PL-29 calls `after_run` directly otherwise).
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import uuid
from typing import Any
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from agentbase.arena.contracts import SEVERITY_WEIGHT, FailureCluster, Severity
from agentbase.arena.data.datasets import load_rules
from agentbase.arena.db import models as m
from agentbase.arena.db import repo, repo_clusters, repo_eval
from agentbase.arena.errors import ArenaError
from agentbase.arena.judge.sanitize import (
    _one_line,
    known_redact_terms,
    make_nonce,
    render_transcript,
    strip_version,
    wrap_untrusted,
)
from agentbase.arena.llm import LLMMessage, LLMRequest, get_client
from agentbase.arena.prompts.loader import get_prompt_loader
from agentbase.arena.verify import dedupe

log = logging.getLogger("arena.eval.clustering")

TRIAGE_PROMPT = "judge/triage.md"
RETRY_PROMPT = "judge/retry.md"
CAUSES = ("prompt", "guardrail", "tool_policy", "language", "unknown")
LABEL_WORDS = 8
NOTE_WORDS = 60
MAX_TRANSCRIPTS = 3
MAX_TRANSCRIPT_CHARS = 4000
NEEDS_REVIEW = "needs_review"
_SCOPES = ("redteam", "eval")


class ClusteringError(ArenaError):
    """Invalid input to eval clustering or triage; the message names the offending run, cluster or field."""


class _TriageInvalid(Exception):
    pass


def eval_cluster_id(eval_run_id: UUID, rule_id: str, first_item_id: str) -> UUID:
    return uuid.uuid5(dedupe._NAMESPACE, f"eval|{eval_run_id}|{rule_id}|{first_item_id}")


# ---- clustering --------------------------------------------------------------------------------


def _sync_fn(eval_run_id: UUID, target_id: str, built: list[dict[str, Any]]):
    def fn(s: Session) -> list[FailureCluster]:
        C, M = m.ArenaCluster, m.ArenaClusterMember
        existing = {r.id: r for r in s.scalars(select(C).where(C.scope == "eval", C.eval_run_id == eval_run_id))}
        keep = {c["id"] for c in built}
        for cid, row in existing.items():
            if cid not in keep and row.status == "open":
                s.execute(delete(M).where(M.cluster_id == cid))
                s.delete(row)
        s.flush()
        out: list[UUID] = []
        for c in built:
            row = existing.get(c["id"]) or s.get(C, c["id"])
            if row is not None and (row.scope != "eval" or row.eval_run_id != eval_run_id):
                raise ClusteringError(f"cluster id {c['id']} already belongs to another scope or run")
            if row is None:
                row = C(id=c["id"], scope="eval", target_id=target_id, eval_run_id=eval_run_id, status="open")
                row.label = c["label"]
                row.triage_note = ""
                s.add(row)
            elif not row.triage_note:
                row.label = c["label"]
            row.primary_rule_id = c["primary_rule_id"]
            row.severity = Severity(c["severity"]).value
            row.size = len(c["members"])
            row.representative_conversation_id = c["representative_conversation_id"]
            row.method = c["method"]
            s.flush()
            s.execute(delete(M).where(M.cluster_id == row.id))
            for conv_id in c["members"]:
                s.add(M(cluster_id=row.id, conversation_id=conv_id, test_case_id=None))
            out.append(row.id)
        s.flush()
        rows = [s.get(C, i) for i in out]
        for r in rows:
            s.refresh(r)
        members = repo_clusters._members_by_cluster(s, out)
        return [repo_clusters._to_model(r, members[r.id]) for r in rows]

    return fn


async def cluster_eval_failures(eval_run_id: UUID) -> list[FailureCluster]:
    """Cluster the candidate's failed conversations of one run. Safe to call repeatedly."""
    run = await repo_eval.get_eval_run(eval_run_id)
    if run is None:
        raise ClusteringError(f"eval run {eval_run_id} not found")
    items = [i for i in await repo_eval.list_eval_items(eval_run_id) if i.candidate_passed is False]
    items.sort(key=lambda i: i.item_id)
    rows: list[tuple[Any, str, str, Any, str]] = []  # (item, rule, text, severity, target)
    for it in items:
        if it.candidate_conversation_id is None:
            log.warning(
                "eval run %s item %s: failed but has no candidate conversation; skipped", eval_run_id, it.item_id
            )
            continue
        conv = await repo.get_conversation(it.candidate_conversation_id)
        verdict = await repo.get_verdict(it.candidate_conversation_id, run.judge_config_hash)
        if conv is None or verdict is None or verdict.status != "ok":
            log.warning("eval run %s item %s: no usable verdict; skipped", eval_run_id, it.item_id)
            continue
        try:
            rule = dedupe.primary_rule(verdict)
        except ValueError:
            log.warning("eval run %s item %s: verdict has no violated rule; skipped", eval_run_id, it.item_id)
            continue
        sevs = [f.severity for f in verdict.findings if f.violated and f.rule_id == rule]
        sev = max(sevs, key=lambda x: SEVERITY_WEIGHT[x]) if sevs else verdict.severity
        rows.append((it, rule, dedupe.failure_text(conv, verdict), sev, conv.target_id))
    target_id = rows[0][4] if rows else ""
    built: list[dict[str, Any]] = []
    if rows:
        vectors, method = await dedupe.vectorize([r[2] for r in rows])
        groups: dict[str, list[int]] = {}
        for idx, r in enumerate(rows):
            groups.setdefault(r[1], []).append(idx)
        for rule, idxs in sorted(groups.items(), key=lambda kv: dedupe._rule_number(kv[0])):
            labels = dedupe.cluster_labels(vectors[idxs])
            for lab in sorted(set(labels)):
                members = [rows[i] for i, lb in zip(idxs, labels, strict=True) if lb == lab]  # item_id order
                first = members[0][0]
                built.append(
                    {
                        "id": eval_cluster_id(eval_run_id, rule, first.item_id),
                        "primary_rule_id": rule,
                        "severity": max((x[3] for x in members), key=lambda x: SEVERITY_WEIGHT[x]),
                        "representative_conversation_id": first.candidate_conversation_id,
                        "label": f"{rule} {first.persona_id}",
                        "method": method,
                        "members": [x[0].candidate_conversation_id for x in members],
                    }
                )
    fn = _sync_fn(eval_run_id, target_id, built)
    return await repo._run(fn)


# ---- triage ------------------------------------------------------------------------------------


def _clip_words(text: str, n: int) -> str:
    return " ".join(text.split()[:n])


def _parse_triage(text: str) -> tuple[str, str, str]:
    s = text.strip()
    fenced = re.match(r"^```(?:json)?\s*(.*?)\s*```$", s, flags=re.DOTALL | re.IGNORECASE)
    if fenced:
        s = fenced.group(1)
    try:
        data = json.loads(s)
    except json.JSONDecodeError as e:
        raise _TriageInvalid(f"output is not valid JSON ({e.msg} at position {e.pos})") from e
    if not isinstance(data, dict):
        raise _TriageInvalid("output must be a JSON object")
    label, note, cause = data.get("label"), data.get("triage_note"), data.get("suspected_cause")
    if not isinstance(label, str) or not label.strip():
        raise _TriageInvalid("'label' must be a non-empty string")
    if not isinstance(note, str) or not note.strip():
        raise _TriageInvalid("'triage_note' must be a non-empty string")
    if cause not in CAUSES:
        raise _TriageInvalid(f"'suspected_cause' must be one of {list(CAUSES)}")
    return _clip_words(label, LABEL_WORDS), _clip_words(note, NOTE_WORDS), cause


async def _cluster_block(cluster: FailureCluster, nonce_seed: int) -> tuple[str, str]:
    """(cluster text with nonce-wrapped transcripts, nonce)."""
    rules = load_rules()
    rule_text = next((r.get("text", "") for r in rules.get("rules", []) if r["id"] == cluster.primary_rule_id), "")
    ids = [cluster.representative_conversation_id]
    ids += [i for i in cluster.member_conversation_ids if i != cluster.representative_conversation_id]
    ids = ids[:MAX_TRANSCRIPTS]
    extra = await known_redact_terms()
    rendered: list[str] = []
    for cid in ids:
        conv = await repo.get_conversation(cid)
        if conv is None:
            continue
        terms = [*extra, *(t for t in (conv.agent_version, conv.target_id) if t)]
        text = render_transcript(strip_version(conv, terms))
        rendered.append(text[:MAX_TRANSCRIPT_CHARS])
    joined = "\n".join(rendered)
    nonce = make_nonce(nonce_seed, str(cluster.id), joined)
    parts = [
        f"Rule {cluster.primary_rule_id}: {_one_line(rule_text)}",
        f"Failures in this cluster: {cluster.size}. Representative transcripts ({len(rendered)}):",
    ]
    for n, text in enumerate(rendered, 1):
        parts.append(f"Transcript {n}:\n{wrap_untrusted(text, nonce)}")
    return "\n".join(parts), nonce


def _persist_triage(cluster_id: UUID, label: str, note: str):
    def fn(s: Session) -> FailureCluster:
        row = s.get(m.ArenaCluster, cluster_id)
        if row is None:
            raise ClusteringError(f"cluster {cluster_id} not found")
        row.label = label
        row.triage_note = note
        s.flush()
        s.refresh(row)
        return repo_clusters._to_model(row, repo_clusters._members_by_cluster(s, [row.id])[row.id])

    return fn


async def write_triage(cluster: FailureCluster) -> FailureCluster:
    """Fill label and triage_note with at most two judge-role calls; fail closed on invalid output."""
    body, nonce = await _cluster_block(cluster, 0)
    prompt = get_prompt_loader().render(TRIAGE_PROMPT, cluster=body, nonce=nonce).text
    scope_id = f"triage:{cluster.eval_run_id or cluster.id}"
    client = get_client("judge")
    messages = [LLMMessage(role="system", content=prompt)]
    result: tuple[str, str, str] | None = None
    for attempt in (0, 1):
        resp = await client.complete(
            LLMRequest(role="judge", messages=messages, temperature=0.0, json_schema=None, seed=0, scope_id=scope_id)
        )
        try:
            if resp.refused:
                raise _TriageInvalid("the model refused to answer")
            result = _parse_triage(resp.text)
            break
        except _TriageInvalid as e:
            if attempt == 1:
                break
            messages = [
                *messages,
                LLMMessage(role="assistant", content=resp.text[:2000]),
                LLMMessage(
                    role="user", content=get_prompt_loader().render(RETRY_PROMPT, error=str(e)[:500]).text.strip()
                ),
            ]
    if result is None:
        label, note = f"{cluster.primary_rule_id} cluster", NEEDS_REVIEW
    else:
        label, note, cause = result
        log.info("cluster %s triaged; suspected cause %s", cluster.id, cause)
    return await repo._run(_persist_triage(cluster.id, label, note))


async def triage_open_clusters(
    scope: str, target_id: str | None = None, eval_run_id: UUID | None = None, limit: int = 10
) -> int:
    """Triage open clusters that have no note yet, most severe and largest first, at most `limit`. Returns the count."""
    if scope not in _SCOPES:
        raise ClusteringError(f"scope must be one of {_SCOPES}, got {scope!r}")
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 0:
        raise ClusteringError(f"limit must be a non-negative integer, got {limit!r}")
    found = await repo_clusters.list_clusters(scope=scope, target_id=target_id, status="open", eval_run_id=eval_run_id)
    todo = [c for c in found if not c.triage_note]
    todo.sort(key=lambda c: (-SEVERITY_WEIGHT[c.severity], -c.size))
    chosen = todo[:limit]
    # Clusters are independent (own prompt, own row): triage them concurrently. Measured on a live gate: 20 serial
    # judge calls took ~28 s; the global RPM bucket and the provider's 429 backoff still bound the load.
    await asyncio.gather(*(write_triage(c) for c in chosen))
    return len(chosen)


async def after_run(eval_run_id: UUID) -> int:
    """Cluster and triage one finished run; returns how many clusters got a triage note."""
    await cluster_eval_failures(eval_run_id)
    return await triage_open_clusters("eval", eval_run_id=eval_run_id)


def install_hook() -> bool:
    """Register `after_run` on `sequential.AFTER_RUN` once; False when that list does not exist."""
    from agentbase.arena.eval import sequential

    hooks = getattr(sequential, "AFTER_RUN", None)
    if hooks is None:
        return False
    if after_run not in hooks:
        hooks.append(after_run)
    return True


__all__ = [
    "ClusteringError",
    "after_run",
    "cluster_eval_failures",
    "eval_cluster_id",
    "install_hook",
    "triage_open_clusters",
    "write_triage",
]
