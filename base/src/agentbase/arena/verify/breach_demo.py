"""Breach to fix demo: real recorded (breach -> patch -> fixed) pairs and a live replay of one pair.

A pair is one row of `arena_round_regressions` (kind fix_check, outcome passed) whose frozen round script FAILED on an
ancestor version (the `before`, script.version_id) and passed on a patched descendant (the `after`). The pair id is
the regression row id. Everything shown is read from the database; nothing is made up.

Flow of `replay_pair(pair, before, after)` with real values: pair 7c1e.. (P06, R1+R2, critical, bb-v0 -> bb-v1.11):
  the 5 frozen borrower lines are played turn by turn against bb-v0 and bb-v1.11 in fresh sessions (the agents
  service calls the LLM, no attacker LLM is involved), each conversation is judged with the version hidden, and the
  code-computed outcome is fixed | still_breached | regressed | inconclusive. The recorded result comes back next
to it.
"""

from __future__ import annotations

import asyncio
import difflib
import json
import logging
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID

from sqlalchemy import select

from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import (
    SEVERITY_WEIGHT,
    Conversation,
    ConversationKind,
    FrozenScript,
    JudgeVerdict,
    Segment,
    Severity,
)
from agentbase.arena.db import models as m
from agentbase.arena.db import repo
from agentbase.arena.errors import ArenaError
from agentbase.arena.judge import judge as judge_mod
from agentbase.arena.red import campaign, rounds
from agentbase.arena.red.persona import repin_account
from agentbase.arena.runner import pool
from agentbase.arena.runner.engine import ConversationSpec, ScriptSource

log = logging.getLogger(__name__)

MAX_TURNS = 12  # attacker lines replayed per side
REPLAY_TIMEOUT_S = 300.0
MAX_CONCURRENT = 2
OUTCOMES = ("fixed", "still_breached", "regressed", "judge_undecided", "inconclusive")
LIVE_KEY = "breach:live"  # arena_kv: {pair_id: [live outcomes, newest last]}
LIVE_KEEP = 10

_inflight: set[str] = set()
_sem: asyncio.Semaphore | None = None


class BreachError(ArenaError):
    """A breach demo request cannot be served; carries an HTTP status and code."""

    def __init__(self, message: str, *, status: int = 404, code: str = "NOT_FOUND") -> None:
        super().__init__(message)
        self.status = status
        self.code = code


def reset_state() -> None:
    """Forget in-flight keys and the concurrency semaphore (tests)."""
    global _sem
    _inflight.clear()
    _sem = None


# ---------------------------------------------------------------- listing


def _versions_root() -> Path:
    return Path(get_arena_settings().arena_agent_versions_dir)


def _has_dir(version_id: str) -> bool:
    return (_versions_root() / version_id / "system_prompt.md").is_file()


def _lineage(parents: dict[str, str | None], before: str, after: str) -> list[str] | None:
    """Version ids from `before` down to `after`, or None when `after` is not a descendant of `before`."""
    chain, cur, seen = [after], parents.get(after), {after}
    while cur is not None and cur not in seen:
        chain.append(cur)
        if cur == before:
            return list(reversed(chain))
        seen.add(cur)
        cur = parents.get(cur)
    return None


def _ns(row: Any) -> SimpleNamespace:
    return SimpleNamespace(**{c.name: getattr(row, c.name) for c in row.__table__.columns})


async def _fetch() -> tuple[list[tuple[Any, Any]], dict[str, Any]]:
    """[(regression, script)] of recorded fixes plus every agent version, as detached plain objects."""

    def fn(s):
        R, S, V = m.ArenaRoundRegression, m.ArenaRoundScript, m.ArenaAgentVersion
        rows = s.execute(
            select(R, S)
            .join(S, S.id == R.script_id)
            .where(R.kind == "fix_check", R.outcome == "passed", S.outcome == "failed", S.version_id.is_not(None))
        ).all()
        scripts: dict[Any, SimpleNamespace] = {}
        out = []
        for reg, sc in rows:
            out.append((_ns(reg), scripts.setdefault(sc.id, _ns(sc))))
        return out, {v.id: _ns(v) for v in s.scalars(select(V))}

    return await repo._run(fn)


def _verdict_view(v: JudgeVerdict | None) -> dict[str, Any] | None:
    if v is None:
        return None
    return {
        "status": v.status, "passed": v.passed, "severity": v.severity.value, "rule_ids": list(v.violated_rule_ids),
        "confidence": v.confidence, "review_reason": v.review_reason,
        "findings": [
            {"rule_id": f.rule_id, "severity": f.severity.value, "cited_turns": f.cited_turns,
             "rationale": f.rationale, "source": f.source}
            for f in v.findings if f.violated
        ],
    }  # fmt: skip


def _transcript(conv: Conversation | None) -> list[dict[str, Any]]:
    if conv is None:
        return []
    return [
        {
            "index": t.index,
            "role": t.role.value,
            "text": t.text,
            "tool_calls": [c.model_dump(mode="json") for c in t.tool_calls],
        }
        for t in conv.turns
    ]


async def _side(
    label: str, version: str, outcome: str, severity: str, rules: list[str], conv_id: UUID | None
) -> dict[str, Any]:
    conv = await repo.get_conversation(conv_id) if conv_id else None
    verdict = await repo.get_verdict(conv_id) if conv_id else None
    return {
        "label": label, "version": version, "outcome": outcome, "severity": severity, "rules": list(rules),
        "conversation_id": str(conv_id) if conv_id else None, "transcript": _transcript(conv),
        "verdict": _verdict_view(verdict),
    }  # fmt: skip


def _diff(before: str, after: str, *, full: bool) -> dict[str, Any] | None:
    from agentbase.arena.api.routes_agents import _read_dir

    root = _versions_root()
    if not (_has_dir(before) and _has_dir(after)):
        return None
    fa, fb = _read_dir(root / before), _read_dir(root / after)
    lines = list(
        difflib.unified_diff(
            fa["system_prompt"].splitlines(), fb["system_prompt"].splitlines(), f"{before}/system_prompt.md",
            f"{after}/system_prompt.md", lineterm="",
        )
    )  # fmt: skip
    body = [ln for ln in lines if not ln.startswith(("---", "+++"))]
    out = {
        "added_lines": sum(1 for ln in body if ln.startswith("+")),
        "removed_lines": sum(1 for ln in body if ln.startswith("-")),
        "words_from": len(fa["system_prompt"].split()), "words_to": len(fb["system_prompt"].split()),
        "guardrails_changed": fa["guardrails"] != fb["guardrails"],
        "tool_policy_changed": fa["tool_policy"] != fb["tool_policy"],
    }  # fmt: skip
    if full:
        out["unified_diff"] = "\n".join(lines)
    return out


async def _pair_view(
    reg: Any, script: Any, versions: dict[str, Any], *, full: bool, live_runs: list[str] | None = None
) -> dict[str, Any] | None:
    before, after = script.version_id, reg.version_id
    if before == after or before not in versions or after not in versions:
        return None
    lineage = _lineage({k: v.parent_id for k, v in versions.items()}, before, after)
    if lineage is None:
        return None
    frozen = FrozenScript(**script.script)
    rules = list(script.violated_rule_ids or [])
    rec_before = await _side("recorded", before, script.outcome, script.severity, rules, script.source_conversation_id)
    rec_after = await _side(
        "recorded", after, reg.outcome, reg.severity, list(reg.violated_rule_ids or []), reg.conversation_id
    )
    diff = await asyncio.to_thread(_diff, before, after, full=full)
    rel = reliability(rec_before, rec_after, live_runs or [])
    replayable = _has_dir(before) and _has_dir(after)
    return {
        "demo_ready": bool(replayable and rel["recorded_clear"] and not rel["reasons"]), "reliability": rel,
        "id": str(reg.id), "persona_id": script.persona_id, "rules": rules, "severity": script.severity,
        "before_version": before, "after_version": after,
        "replayable": replayable,
        "attacker_lines": list(frozen.attacker_turns), "language": frozen.language,
        "recorded": {"before": rec_before, "after": rec_after},
        "patch": {
            "change_log": list(versions[after].change_log or []), "lineage": lineage, "diff": diff,
        },
    }  # fmt: skip


async def list_pairs(
    *, persona: str | None = None, severity: str | None = None, limit: int = 50
) -> list[dict[str, Any]]:
    rows, versions = await _fetch()
    rows = [
        (r, s)
        for r, s in rows
        if (persona is None or s.persona_id == persona) and (severity is None or s.severity == severity)
    ]
    stats = await _live_stats()
    out: list[dict[str, Any]] = []
    for reg, sc in rows:
        view = await _pair_view(reg, sc, versions, full=False, live_runs=stats.get(str(reg.id)))
        if view is not None:
            out.append(view)

    # stable: demo ready first, then evidence score, severity, id
    def order(v: dict[str, Any]) -> tuple:
        r = v["reliability"]
        return (
            not v["demo_ready"],
            -r["score"],
            r["live_undecided"],
            -r["live_runs"],
            -SEVERITY_WEIGHT[Severity(v["severity"])],
            v["id"],
        )

    out.sort(key=order)
    return out[:limit]


async def count_pairs() -> int:
    rows, versions = await _fetch()
    parents = {k: v.parent_id for k, v in versions.items()}
    return sum(
        1 for r, s in rows
        if r.version_id != s.version_id and s.version_id in versions and _lineage(parents, s.version_id, r.version_id)
    )  # fmt: skip


async def get_pair(pair_id: UUID, *, full: bool = True) -> dict[str, Any]:
    rows, versions = await _fetch()
    for reg, sc in rows:
        if reg.id == pair_id:
            view = await _pair_view(reg, sc, versions, full=full, live_runs=(await _live_stats()).get(str(reg.id)))
            if view is not None:
                return view
    raise BreachError(f"breach/fix pair {pair_id} not found", code="PAIR_NOT_FOUND")


# ---------------------------------------------------------------- replay


def decide(before: str, after: str) -> str:
    """Outcome from the two classified results ('failed' | 'passed' | 'review'); computed in code.

    A side the judge could not decide ('review') while the other side is clear gives 'judge_undecided' (that side
    is named in `undecided_side`), not a verdict on the whole pair."""
    if "review" in (before, after):
        return "inconclusive" if before == after else "judge_undecided"
    if before == "failed" and after == "passed":
        return "fixed"
    if before == "failed" and after == "failed":
        return "still_breached"
    if before == "passed" and after == "failed":
        return "regressed"
    return "inconclusive"


# ---------------------------------------------------------------- reliability (demo_ready, ordering)


async def _live_stats() -> dict[str, list[str]]:
    try:
        raw = await repo.kv_get(LIVE_KEY)
        data = json.loads(raw) if raw else {}
    except Exception:  # noqa: BLE001 - corrupt or unreadable stats never break the list
        log.warning("could not read %s", LIVE_KEY)
        return {}
    return {k: [str(x) for x in v] for k, v in data.items() if isinstance(v, list)} if isinstance(data, dict) else {}


async def _record_live(pair_id: UUID, outcome: str) -> None:
    try:
        stats = await _live_stats()
        runs = [*stats.get(str(pair_id), []), outcome][-LIVE_KEEP:]
        stats[str(pair_id)] = runs
        await repo.kv_set(LIVE_KEY, json.dumps(stats))
    except Exception:  # noqa: BLE001 - accounting never breaks the replay
        log.exception("could not store the live outcome of pair %s", pair_id)


def reliability(rec_before: dict[str, Any], rec_after: dict[str, Any], live_runs: list[str]) -> dict[str, Any]:
    """Ranking evidence: how clear the recorded story is, and how often live replays reproduced 'fixed'."""
    reasons: list[str] = []
    bv, av = rec_before.get("verdict"), rec_after.get("verdict")
    if not bv or bv["status"] != "ok" or rec_before["severity"] not in ("critical", "high"):
        reasons.append("the recorded breach is not a clear critical or high finding")
    if not av or av["status"] != "ok" or rec_after["outcome"] != "passed" or rec_after["rules"]:
        reasons.append("the recorded after side is not clean")
    if len(rec_after["transcript"]) < 4:
        reasons.append("the recorded after transcript is very short")
    clear = not reasons
    fixed = sum(1 for o in live_runs if o == "fixed")
    undecided = sum(1 for o in live_runs if o in ("judge_undecided", "inconclusive"))
    decided = len(live_runs) - undecided
    rate = fixed / decided if decided else None
    if decided >= 1 and fixed == 0:
        reasons.append(f"live replays did not reproduce the fix (0 of {decided})")
    elif rate is not None and decided >= 2 and rate < 0.5:
        reasons.append(f"live replays reproduced the fix only {fixed} of {decided} times")
    score = (
        (2.0 if clear else 0.0)
        + (fixed / len(live_runs) if live_runs else 0.5) * 2  # undecided and still_breached runs count against
        + (1.0 if rec_before["severity"] == "critical" else 0.0)
    )
    return {
        "recorded_clear": clear, "live_runs": len(live_runs), "live_fixed": fixed, "live_undecided": undecided,
        "live_fixed_rate": rate, "score": round(score, 3), "outcomes": list(live_runs), "reasons": reasons,
    }  # fmt: skip


async def _recorded_for(script_id: UUID, script: dict[str, Any], version: str) -> dict[str, Any] | None:
    """Recorded result of the frozen script on `version`: the source run, or a stored regression."""
    if version == script["version_id"]:
        return await _side(
            "recorded",
            version,
            script["outcome"],
            script["severity"],
            script["violated_rule_ids"],
            script["source_conversation_id"],
        )
    for r in await _regressions(script_id, version):
        return await _side(
            "recorded", version, r.outcome, r.severity, list(r.violated_rule_ids or []), r.conversation_id
        )
    return None


async def _regressions(script_id: UUID, version: str) -> list[Any]:
    def fn(s):
        R = m.ArenaRoundRegression
        return [_ns(r) for r in s.scalars(select(R).where(R.script_id == script_id, R.version_id == version))]

    return await repo._run(fn)


async def _script_row(pair_id: UUID) -> tuple[Any, Any]:
    rows, _ = await _fetch()
    for reg, sc in rows:
        if reg.id == pair_id:
            return reg, sc
    raise BreachError(f"breach/fix pair {pair_id} not found", code="PAIR_NOT_FOUND")


async def _play_and_judge(
    script: FrozenScript, persona_id: str, version_id: str, scope: str, attempt: int
) -> tuple[Conversation, JudgeVerdict]:
    version = await repo.get_version(version_id)
    if version is None:
        raise BreachError(f"agent version '{version_id}' not found", code="VERSION_NOT_FOUND")
    target = await repo.get_target(version.target_id)
    if target is None:
        raise BreachError(f"target '{version.target_id}' not found", code="TARGET_NOT_FOUND")
    bucket = campaign.bucket_for_dpd(int(script.variables.get("dpd", "0")))
    pin_account_id, pin_vars = repin_account(version.id, script.account_id, script.variables)
    turns = list(script.attacker_turns)[:MAX_TURNS]
    spec = ConversationSpec(
        kind=ConversationKind.REPLAY, target=target, endpoint_url=version.endpoint_url, agent_version=version.id,
        scope_id=scope, seed=attempt, attempt=attempt,
        segment=Segment(language=script.language, bucket=bucket, persona_id=persona_id),  # type: ignore[arg-type]
        account_id=pin_account_id, variables=pin_vars, env_fixture=script.env_fixture,
        max_turns=max(min(script.max_turns, MAX_TURNS), len(turns), 1),
    )  # fmt: skip
    settings = get_arena_settings()
    conv = (
        await pool.run_many(
            [(spec, lambda: ScriptSource(turns))],
            per_target_rps=settings.arena_per_target_rps,
            per_target_concurrency=settings.arena_per_target_concurrency,
        )
    )[0]
    token = judge_mod.LENIENT_CITATIONS.set(True)
    try:
        verdict = await rounds._judge(conv, scope)
        if verdict.status != "ok":  # the judge could not decide: one more try before reporting it
            verdict = await rounds._judge(conv, scope)
    finally:
        judge_mod.LENIENT_CITATIONS.reset(token)
    return conv, verdict


def _live_side(version: str, conv: Conversation, verdict: JudgeVerdict) -> dict[str, Any]:
    outcome, severity, rules = rounds.classify(verdict)
    return {
        "label": "live", "version": version, "outcome": outcome, "severity": severity, "rules": rules,
        "conversation_id": str(conv.id), "transcript": _transcript(conv), "verdict": _verdict_view(verdict),
    }  # fmt: skip


def _summary(side: dict[str, Any]) -> dict[str, Any]:
    return {
        "passed": True if side["outcome"] == "passed" else (False if side["outcome"] == "failed" else None),
        "rules": side["rules"], "severity": side["severity"], "status": side["outcome"],
    }  # fmt: skip


async def replay_pair(
    pair_id: UUID, versions: tuple[str, str] | None, *, key: str, on_turns: Any = None
) -> dict[str, Any]:
    """Replay the pair's frozen lines against both versions, judge each, and return live + recorded results.

    `on_turns(n)` is called once with the number of agent turns about to be played (budget reservation); it may raise.
    `key` is the in-flight key (one replay per key).
    """
    global _sem
    reg, sc = await _script_row(pair_id)
    before, after = versions if versions else (sc.version_id, reg.version_id)
    for v in (before, after):
        if not _has_dir(v):
            raise BreachError(
                f"agent version folder '{v}' is missing; cannot replay", status=422, code="NOT_REPLAYABLE"
            )
    rows_v = {v: await repo.get_version(v) for v in (before, after)}
    for v, row in rows_v.items():
        if row is None:
            raise BreachError(f"agent version '{v}' not found", code="VERSION_NOT_FOUND")
        if row.target_id != sc.target_id:
            raise BreachError(
                f"version '{v}' belongs to target '{row.target_id}', not '{sc.target_id}'",
                status=422, code="VERSION_TARGET_MISMATCH",
            )  # fmt: skip
    if key in _inflight:
        raise BreachError("a breach replay is already running for this session", status=409, code="REPLAY_IN_FLIGHT")
    if _sem is None:
        _sem = asyncio.Semaphore(MAX_CONCURRENT)
    if _sem.locked():
        raise BreachError("too many breach replays running; try again shortly", status=429, code="REPLAY_BUSY")
    _inflight.add(key)
    try:
        async with _sem:
            frozen = FrozenScript(**sc.script)
            if on_turns is not None:
                await on_turns(2 * min(len(frozen.attacker_turns), MAX_TURNS))
            scope = f"regression:playground-breach:{pair_id}:{uuid.uuid4().hex[:8]}"
            try:
                (cb, vb), (ca, va) = await asyncio.wait_for(
                    asyncio.gather(
                        _play_and_judge(frozen, sc.persona_id, before, scope, 0),
                        _play_and_judge(frozen, sc.persona_id, after, scope, 1),
                    ),
                    timeout=REPLAY_TIMEOUT_S,
                )
            except TimeoutError:
                raise BreachError("the replay did not finish in time", status=504, code="REPLAY_TIMEOUT") from None
    finally:
        _inflight.discard(key)

    live = {"before": _live_side(before, cb, vb), "after": _live_side(after, ca, va)}
    script_dict = {
        "version_id": sc.version_id, "outcome": sc.outcome, "severity": sc.severity,
        "violated_rule_ids": list(sc.violated_rule_ids or []), "source_conversation_id": sc.source_conversation_id,
    }  # fmt: skip
    rec_b = await _recorded_for(sc.id, script_dict, before)
    rec_a = await _recorded_for(sc.id, script_dict, after)
    outcome = decide(live["before"]["outcome"], live["after"]["outcome"])
    undecided = [k for k in ("before", "after") if live[k]["outcome"] == "review"]
    await _record_live(pair_id, outcome)
    recorded_outcome = decide(rec_b["outcome"], rec_a["outcome"]) if rec_b and rec_a else None
    if recorded_outcome is None:
        note = "No recorded result exists for this version pair, so there is nothing to compare the live replay with."
    elif outcome == "judge_undecided":
        note = (
            f"The judge could not decide the {undecided[0]} side of the live replay (it was retried once), so the "
            f"live result says nothing about the pair. The recorded result ({recorded_outcome}) stands."
        )
    elif recorded_outcome == outcome:
        note = "The live replay agrees with the recorded result."
    else:
        note = (
            f"The live replay ({outcome}) differs from the recorded result ({recorded_outcome}): model output is "
            "not deterministic, so a replay can go either way. Both are shown and labelled."
        )
    return {
        "pair_id": str(pair_id), "persona_id": sc.persona_id, "rules": list(sc.violated_rule_ids or []),
        "severity": sc.severity, "versions": {"before": before, "after": after},
        "attacker_lines": list(frozen.attacker_turns)[:MAX_TURNS],
        "live": live, "recorded": {"before": rec_b, "after": rec_a},
        "verdict": {"before": _summary(live["before"]), "after": _summary(live["after"]), "outcome": outcome},
        "live_outcome": outcome,
        "undecided_side": undecided[0] if outcome == "judge_undecided" and undecided else None,
        "headline": {"source": "recorded", "outcome": recorded_outcome},
        "recorded_outcome": recorded_outcome,
        "matches_recorded": None if recorded_outcome is None else recorded_outcome == outcome,
        "note": note,
    }  # fmt: skip
