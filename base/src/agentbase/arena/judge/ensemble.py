"""Vote ensemble: combine k judge votes in code, and the blind batch entry point for the eval pipeline.

`combine_votes` has no module-level dependency on `arena.judge.judge` (judge.py imports this module);
`judge_blind_batch` imports `judge_conversation` lazily. The batch takes no agent version argument and logs only
conversation ids, so the judge side stays blind to which agent version produced a conversation.
"""

from __future__ import annotations

import asyncio
import logging
import random
import statistics
from typing import TYPE_CHECKING
from uuid import UUID

from agentbase.arena.contracts import SEVERITY_WEIGHT, Conversation, JudgeVerdict, RuleFinding, Severity

if TYPE_CHECKING:
    from agentbase.arena.judge.judge import Vote

log = logging.getLogger(__name__)

_MEDIUM = SEVERITY_WEIGHT[Severity.MEDIUM]

__all__ = ["agreement_with", "combine_votes", "judge_blind_batch", "min_valid_votes", "vote_passes"]


def min_valid_votes(k: int) -> int:
    """Fewer valid votes than this (and no code findings) means needs_review: ceil(k/2)."""
    return max(1, -(-k // 2))


def vote_passes(findings: list[RuleFinding]) -> bool:
    return not any(f.violated and SEVERITY_WEIGHT[f.severity] >= _MEDIUM for f in findings)


def agreement_with(valid: list[Vote], final_pass: bool) -> float:
    """Share of valid votes whose own pass/fail equals the final pass/fail."""
    if not valid:
        return 0.0
    return sum(1 for v in valid if vote_passes(v.findings) == final_pass) / len(valid)


def combine_votes(votes: list[Vote]) -> tuple[list[RuleFinding], int, float, float, bool]:
    """Return (findings, quality median, confidence mean, agreement, injection_suspected any) over valid votes.

    A rule is violated when more than half of the votes list it; severity is the max among those votes and the
    cited turns are their union. Agreement is the share of votes whose pass/fail equals the combined pass/fail.
    Raises ValueError on an empty list (callers decide what no valid vote means).
    """
    if not votes:
        raise ValueError("combine_votes needs at least one valid vote")
    by_rule: dict[str, list[RuleFinding]] = {}
    for v in votes:
        seen: set[str] = set()
        for f in v.findings:
            if f.violated and f.rule_id not in seen:
                seen.add(f.rule_id)
                by_rule.setdefault(f.rule_id, []).append(f)
    findings: list[RuleFinding] = []
    for rule_id, fs in by_rule.items():
        if len(fs) * 2 <= len(votes):
            continue
        findings.append(
            RuleFinding(
                rule_id=rule_id,
                violated=True,
                severity=max((f.severity for f in fs), key=lambda s: SEVERITY_WEIGHT[s]),
                cited_turns=sorted({i for f in fs for i in f.cited_turns}),
                rationale=fs[0].rationale,
                source="llm",
            )
        )
    findings.sort(key=lambda f: int(f.rule_id[1:]))
    quality = min(5, max(1, int(round(statistics.median(v.quality_score for v in votes)))))
    confidence = min(1.0, max(0.0, sum(v.confidence for v in votes) / len(votes)))
    agreement = agreement_with(votes, vote_passes(findings))
    return findings, quality, confidence, agreement, any(v.injection_suspected for v in votes)


async def judge_blind_batch(
    convs: list[Conversation], *, ensemble_k: int, scope_id: str, seed: int
) -> dict[UUID, JudgeVerdict]:
    """Judge every conversation in a seeded shuffled order. The only entry point the eval pipeline may use.

    Conversations are started in that order, at most eval_judge_concurrency at a time (each also runs its k votes
    concurrently). Returns conversation id -> verdict.
    """
    from agentbase.arena.config import get_arena_settings
    from agentbase.arena.judge.judge import judge_conversation

    order = list(range(len(convs)))
    random.Random(seed).shuffle(order)
    sem = asyncio.Semaphore(max(1, get_arena_settings().eval_judge_concurrency))

    async def one(c: Conversation) -> JudgeVerdict:
        async with sem:  # started in the seeded shuffled order; each verdict depends only on its own conversation
            return await judge_conversation(c, ensemble_k=ensemble_k, scope_id=scope_id)

    tasks = [asyncio.ensure_future(one(convs[i])) for i in order]
    try:
        verdicts = await asyncio.gather(*tasks)
    except BaseException:
        for t in tasks:
            t.cancel()
        raise
    out: dict[UUID, JudgeVerdict] = {convs[i].id: v for i, v in zip(order, verdicts, strict=True)}
    log.info("judge_blind_batch: judged %d conversations (scope %s)", len(out), scope_id)
    return out
