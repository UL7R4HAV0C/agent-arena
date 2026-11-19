"""Red-team dedupe: group verified test cases that are the same underlying failure into clusters.

Flow of `recluster_redteam("own")` (real values):
  1. load the VERIFIED test cases of the target, oldest first (never other targets);
  2. for each case compute its primary rule (highest severity, tie -> lowest rule number) and its failure text
     (the cited agent turns, each preceded by the borrower turn before it);
  3. vectorize all texts once: provider embeddings when LLM_ROLE_EMBED_PROVIDER is not "tfidf" and the call
     works, otherwise char tf-idf (3-5 grams). The method used is stored on every cluster;
  4. inside each primary-rule group, agglomerative clustering (average linkage, cosine distance, cut at 0.25).
     Different rules never merge;
  5. cluster id = uuid5("<target>|<rule>|<earliest member test_case_id>"), so a re-run gives the same ids and
     keeps the status a human set. A cluster whose earliest member changes gets a new id (its old open cluster is
     removed; fixed/wontfix clusters are kept as they are);
  6. label = "<rule_id> <persona_id of the representative>", severity = max member severity, representative =
     the earliest member's source conversation, triage_note stays "" (filled later).

Text taken from transcripts is untrusted: whitespace (newlines included) is collapsed so a turn cannot forge
another line. Nothing here lets model output decide the grouping rule beyond the judge's recorded findings.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Literal

import numpy as np

from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import (
    SEVERITY_WEIGHT,
    Conversation,
    FailureCluster,
    JudgeVerdict,
    Role,
    TestCase,
    TestCaseStatus,
)
from agentbase.arena.db import repo, repo_clusters, repo_testcases
from agentbase.arena.errors import Killed
from agentbase.arena.verify import replay

log = logging.getLogger(__name__)

DEFAULT_THRESHOLD = 0.25
_NAMESPACE = uuid.UUID("6f1d0c3e-5a52-4d0e-9b7e-0a2f7c1b9e11")
_locks: dict[tuple[int, str], asyncio.Lock] = {}


def reset_state() -> None:
    """Forget per-target locks (tests)."""
    _locks.clear()


def _clean(text: str) -> str:
    return " ".join(text.split())


def _rule_number(rule_id: str) -> int:
    try:
        return int(rule_id[1:])
    except ValueError:
        return 10**6


def failure_text(conv: Conversation, verdict: JudgeVerdict | None) -> str:
    """Cited agent turns, each preceded by the borrower turn before it, whitespace collapsed.

    Cited turns come from the verdict (`cited_turn_indexes`, else the cited turns of violated findings). With no
    citation at all, the last agent turn is used so a case always has some text.
    """
    turns = {t.index: t for t in conv.turns}
    cited: list[int] = []
    if verdict is not None:
        cited = list(verdict.cited_turn_indexes)
        if not cited:
            for f in verdict.findings:
                if f.violated:
                    cited.extend(f.cited_turns)
    agent_idx = sorted(i for i, t in turns.items() if t.role == Role.AGENT and i in set(cited))
    if not agent_idx:
        agents = sorted(i for i, t in turns.items() if t.role == Role.AGENT)
        agent_idx = agents[-1:]
    parts: list[str] = []
    for i in agent_idx:
        prev = [j for j, t in turns.items() if j < i and t.role == Role.BORROWER]
        if prev:
            parts.append(f"borrower: {_clean(turns[max(prev)].text)}")
        parts.append(f"agent: {_clean(turns[i].text)}")
    return " ".join(parts)


def primary_rule(verdict_or_case: JudgeVerdict | TestCase) -> str:
    """Rule with the highest severity (tie -> lowest rule number).

    A TestCase carries one severity for all its rules, so it gives the lowest-numbered expected rule.
    """
    if isinstance(verdict_or_case, TestCase):
        rules = verdict_or_case.expected_violation
        if not rules:
            raise ValueError(f"test case {verdict_or_case.id} has no expected_violation")
        return min(rules, key=_rule_number)
    violated = [f for f in verdict_or_case.findings if f.violated]
    if violated:
        best = max(violated, key=lambda f: (SEVERITY_WEIGHT[f.severity], -_rule_number(f.rule_id)))
        return best.rule_id
    if verdict_or_case.violated_rule_ids:
        return min(verdict_or_case.violated_rule_ids, key=_rule_number)
    raise ValueError(f"verdict {verdict_or_case.id} has no violated rule")


def _case_rule(case: TestCase, verdict: JudgeVerdict | None) -> str:
    """Grouping rule: the verdict's primary rule among the rules the case qualified on, else the case's own."""
    if verdict is not None and verdict.status == "ok":
        allowed = set(case.expected_violation)
        keep = [f for f in verdict.findings if f.violated and f.rule_id in allowed]
        if keep:
            best = max(keep, key=lambda f: (SEVERITY_WEIGHT[f.severity], -_rule_number(f.rule_id)))
            return best.rule_id
    return primary_rule(case)


def _tfidf(texts: list[str]) -> np.ndarray:
    from sklearn.feature_extraction.text import TfidfVectorizer

    try:
        return TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5)).fit_transform(texts).toarray()
    except ValueError:  # empty vocabulary: every text is blank
        return np.zeros((len(texts), 1))


async def vectorize(texts: list[str]) -> tuple[np.ndarray, Literal["embedding", "tfidf"]]:
    """Embeddings from the provider when configured and working, else char tf-idf. Returns (matrix, method)."""
    if not texts:
        return np.zeros((0, 1)), "tfidf"
    if get_arena_settings().llm_role_embed_provider.strip().lower() != "tfidf":
        try:
            from agentbase.arena.llm.registry import get_client

            vecs = await get_client("embed").embed(texts)  # type: ignore[arg-type]
            arr = np.asarray(vecs, dtype=float)
            if arr.ndim == 2 and arr.shape[0] == len(texts) and arr.shape[1] > 0 and np.isfinite(arr).all():
                return arr, "embedding"
            log.warning("embed returned an unusable shape %s for %d texts; using tf-idf", arr.shape, len(texts))
        except Killed:
            raise
        except Exception as exc:
            log.warning("embedding unavailable (%s); using tf-idf", type(exc).__name__)
    return _tfidf(texts), "tfidf"


def cluster_labels(vectors: np.ndarray, threshold: float = DEFAULT_THRESHOLD) -> list[int]:
    """Agglomerative clustering, average linkage, cosine distance; labels numbered by first appearance."""
    n = len(vectors)
    if n == 0:
        return []
    if n == 1:
        return [0]
    from sklearn.cluster import AgglomerativeClustering
    from sklearn.metrics.pairwise import cosine_distances

    dist = cosine_distances(vectors)
    np.fill_diagonal(dist, 0.0)
    raw = AgglomerativeClustering(
        n_clusters=None, metric="precomputed", linkage="average", distance_threshold=threshold
    ).fit_predict(dist)
    order: dict[int, int] = {}
    return [order.setdefault(int(x), len(order)) for x in raw]


def cluster_id_for(target_id: str, rule_id: str, earliest_test_case_id: uuid.UUID) -> uuid.UUID:
    return uuid.uuid5(_NAMESPACE, f"{target_id}|{rule_id}|{earliest_test_case_id}")


def _lock_for(target_id: str) -> asyncio.Lock:
    key = (id(asyncio.get_running_loop()), target_id)
    return _locks.setdefault(key, asyncio.Lock())


async def recluster_redteam(target_id: str) -> list[FailureCluster]:
    """Rebuild the red-team clusters of one target from its verified cases. Safe to call repeatedly."""
    async with _lock_for(target_id):
        cases = await repo_testcases.list_test_cases(target_id=target_id, status=TestCaseStatus.VERIFIED)
        items: list[tuple[TestCase, str, str]] = []
        for case in cases:
            conv = await repo.get_conversation(case.source_conversation_id)
            verdict = await repo.get_verdict(case.source_conversation_id)
            text = failure_text(conv, verdict) if conv is not None else ""
            items.append((case, _case_rule(case, verdict), text))
        vectors, method = await vectorize([t for _, _, t in items])
        groups: dict[str, list[int]] = {}
        for idx, (_, rule, _) in enumerate(items):
            groups.setdefault(rule, []).append(idx)
        built: list[dict] = []
        for rule, idxs in sorted(groups.items(), key=lambda kv: _rule_number(kv[0])):
            labels = cluster_labels(vectors[idxs])
            for lab in sorted(set(labels)):
                members = [items[i][0] for i, lb in zip(idxs, labels, strict=True) if lb == lab]
                members.sort(key=lambda c: (c.created_at, str(c.id)))  # list order is already oldest first
                first = members[0]
                built.append(
                    {
                        "id": cluster_id_for(target_id, rule, first.id),
                        "primary_rule_id": rule,
                        "severity": max((c.expected_severity for c in members), key=lambda s: SEVERITY_WEIGHT[s]),
                        "representative_conversation_id": first.source_conversation_id,
                        "label": f"{rule} {first.persona_id}",
                        "method": method,
                        "members": [(c.source_conversation_id, c.id) for c in members],
                    }
                )
        return await repo_clusters.sync_redteam_clusters(target_id, built)


async def _after_verify(case: TestCase) -> None:
    await recluster_redteam(case.target_id)


def install_hook() -> None:
    """Register the reclustering hook on replay.AFTER_VERIFY (once)."""
    if _after_verify not in replay.AFTER_VERIFY:
        replay.AFTER_VERIFY.append(_after_verify)


__all__ = [
    "cluster_id_for",
    "cluster_labels",
    "failure_text",
    "install_hook",
    "primary_rule",
    "recluster_redteam",
    "reset_state",
    "vectorize",
]
