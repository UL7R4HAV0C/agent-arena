"""Unseal: compare blind evaluation results with the sealed key of a forged version set.

Flow: key file (roles per version id, regressed segment, planted failures) + a finished rank (verdict, rank and
flagged segments per version) + red-team clusters -> checks, per-version outcomes, planted recall -> report stored
in arena_kv["unseal:<set_name>"].

Only `load_key` in this module reads the key file, and only `unseal` calls it. The key is never written anywhere
else. Roles are never written to arena_agent_versions.

Checks (each present only when the key has a version with that role):
  improved  verdict "improved" and rank 1.
  noise     verdict "equivalent" and no flagged segment.
  segreg    the keyed segment "<dimension>=<value>" is flagged on it and on no other version.
  ordering  improved ranks above noise and above segreg; noise ranks strictly above segreg. Versions tied by
            the ranker share a rank; a tie between improved and noise, or between noise and segreg, fails (the ranker
            could not tell them apart, which is the failure the check exists to catch).

Planted recall: a planted failure is found when a distinct red-team cluster matches it. A cluster matches when at
least one member conversation (or its test case) was found on a ref-planted version and either its primary rule
or any member's expected_violation equals the planted rule_id. Matching is one-to-one (maximum bipartite), so two
planted failures of one rule need two clusters. `planted_recall` is reported next to the checks and is NOT part
of `all_ok`: a missed planted failure is a finding about coverage, not a pipeline malfunction.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from pydantic import BaseModel, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from agentbase.arena.db import models as m
from agentbase.arena.db import repo
from agentbase.arena.errors import ArenaError
from agentbase.arena.eval import rank as rank_mod
from agentbase.arena.forge.forge import ROLES

KV_PREFIX = "unseal:"
PREDICTIONS_PREFIX = "predictions:"


class UnsealError(ArenaError):
    """The key, the rank or a stored report is missing or invalid; the message names the offending field."""


class UnsealRefused(ArenaError):
    """The predictions file does not match the hash published before unsealing."""


class Check(BaseModel):
    name: str
    ok: bool
    detail: str


class VersionOutcome(BaseModel):
    role: str
    verdict: str | None
    rank: int | None
    flagged_segments: list[str]


class PlantedOutcome(BaseModel):
    rule_id: str
    description: str
    found: bool
    cluster_id: UUID | None


class UnsealReport(BaseModel):
    set_name: str
    rank_id: UUID | None
    checks: list[Check]
    versions: dict[str, VersionOutcome]
    planted: list[PlantedOutcome]
    planted_recall: float
    all_ok: bool
    at: datetime


@dataclass
class ClusterFacts:
    """What matching needs to know about one red-team cluster."""

    id: UUID
    primary_rule_id: str
    found_on: set[str] = field(default_factory=set)
    rules: set[str] = field(default_factory=set)  # expected_violation of the members' test cases


# ---- key ------------------------------------------------------------------------------------------


def load_key(path: Path) -> dict:
    """Read and validate the sealed key. The only place the key file is read."""
    try:
        key = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise UnsealError(f"{path}: cannot read key: {exc}") from exc
    if not isinstance(key, dict):
        raise UnsealError(f"{path}: key must be a JSON object")
    if not isinstance(key.get("set_name"), str) or not key["set_name"]:
        raise UnsealError(f"{path}: set_name must be a non-empty string")
    versions = key.get("versions")
    if not isinstance(versions, dict) or not versions:
        raise UnsealError(f"{path}: versions must be a non-empty mapping of version id to role")
    for vid, role in versions.items():
        if role not in ROLES:
            raise UnsealError(f"{path}: versions[{vid!r}] role {role!r} must be one of {list(ROLES)}")
    seg = key.get("regressed_segment")
    if seg is not None and not (isinstance(seg, dict) and {"dimension", "value"} <= set(seg)):
        raise UnsealError(f"{path}: regressed_segment must be null or {{dimension, value}}")
    planted = key.get("planted_failures") or []
    if not isinstance(planted, list) or not all(
        isinstance(p, dict) and isinstance(p.get("rule_id"), str) for p in planted
    ):
        raise UnsealError(f"{path}: planted_failures must be a list of objects with a rule_id")
    return key


# ---- pure evaluation ---------------------------------------------------------------------------------


def _outcomes(key: dict, ranking: dict) -> dict[str, VersionOutcome]:
    by_version = {e["version"]: e for e in ranking.get("ranking", [])}
    out: dict[str, VersionOutcome] = {}
    for vid, role in sorted(key["versions"].items()):
        e = by_version.get(vid)
        out[vid] = VersionOutcome(
            role=role,
            verdict=e["verdict"] if e else None,
            rank=e["rank"] if e else None,
            flagged_segments=list(e["flagged_segments"]) if e else [],
        )
    return out


def _ids(outcomes: dict[str, VersionOutcome], role: str) -> list[str]:
    return [v for v, o in outcomes.items() if o.role == role]


def _check_improved(outcomes: dict[str, VersionOutcome]) -> list[Check]:
    res = []
    for vid in _ids(outcomes, "improved"):
        o = outcomes[vid]
        ok = o.verdict == "improved" and o.rank == 1
        res.append(
            Check(name="improved", ok=ok, detail=f"{vid}: verdict={o.verdict} rank={o.rank}; want improved and rank 1")
        )
    return res


def _check_noise(outcomes: dict[str, VersionOutcome]) -> list[Check]:
    res = []
    for vid in _ids(outcomes, "noise"):
        o = outcomes[vid]
        ok = o.verdict == "equivalent" and not o.flagged_segments
        res.append(
            Check(
                name="noise",
                ok=ok,
                detail=f"{vid}: verdict={o.verdict} flagged={o.flagged_segments}; want equivalent, none flagged",
            )
        )
    return res


def _check_segreg(key: dict, outcomes: dict[str, VersionOutcome]) -> list[Check]:
    ids = _ids(outcomes, "segreg")
    if not ids:
        return []
    seg = key.get("regressed_segment")
    if seg is None:
        return [Check(name="segreg", ok=False, detail="key has a segreg version but regressed_segment is null")]
    label = f"{seg['dimension']}={seg['value']}"
    res = []
    for vid in ids:
        flagged_here = label in outcomes[vid].flagged_segments
        elsewhere = sorted(v for v, o in outcomes.items() if v != vid and label in o.flagged_segments)
        res.append(
            Check(
                name="segreg",
                ok=flagged_here and not elsewhere,
                detail=f"{vid}: {label} flagged on it={flagged_here}, flagged on other versions={elsewhere}",
            )
        )
    return res


def _check_ordering(outcomes: dict[str, VersionOutcome]) -> list[Check]:
    imp, noi, seg = (_ids(outcomes, r) for r in ("improved", "noise", "segreg"))
    res = []

    def rk(v: str) -> int | None:
        return outcomes[v].rank

    for hi_name, hi, lo_name, lo, strict in (
        ("improved", imp, "noise", noi, True),
        ("improved", imp, "segreg", seg, True),
        ("noise", noi, "segreg", seg, True),
    ):
        for a in hi:
            for b in lo:
                ra, rb = rk(a), rk(b)
                if ra is None or rb is None:
                    ok = False
                else:
                    ok = ra < rb if strict else ra <= rb
                rel = "above" if strict else "above or tied with"
                res.append(
                    Check(
                        name="ordering",
                        ok=ok,
                        detail=f"{hi_name} {a} (rank {ra}) must be {rel} {lo_name} {b} (rank {rb})",
                    )
                )
    return res


def _match_planted(
    planted: list[dict], clusters: list[ClusterFacts], planted_versions: set[str]
) -> list[PlantedOutcome]:
    """One-to-one matching of planted failures to clusters (augmenting paths; deterministic order)."""
    usable = sorted(
        (c for c in clusters if c.found_on & planted_versions),
        key=lambda c: str(c.id),
    )
    adj = [
        [j for j, c in enumerate(usable) if p["rule_id"] == c.primary_rule_id or p["rule_id"] in c.rules]
        for p in planted
    ]
    owner: dict[int, int] = {}  # cluster index -> planted index

    def augment(i: int, seen: set[int]) -> bool:
        for j in adj[i]:
            if j in seen:
                continue
            seen.add(j)
            if j not in owner or augment(owner[j], seen):
                owner[j] = i
                return True
        return False

    for i in range(len(planted)):
        augment(i, set())
    cluster_of = {i: j for j, i in owner.items()}
    return [
        PlantedOutcome(
            rule_id=p["rule_id"],
            description=str(p.get("description", "")),
            found=i in cluster_of,
            cluster_id=usable[cluster_of[i]].id if i in cluster_of else None,
        )
        for i, p in enumerate(planted)
    ]


def evaluate(key: dict, ranking: dict, rank_id: UUID | None, clusters: list[ClusterFacts]) -> UnsealReport:
    """Build the report from a validated key, a `rank.ranking` result and cluster facts. No I/O."""
    outcomes = _outcomes(key, ranking)
    checks = [
        *_check_improved(outcomes),
        *_check_noise(outcomes),
        *_check_segreg(key, outcomes),
        *_check_ordering(outcomes),
    ]
    planted_spec = list(key.get("planted_failures") or [])
    planted = _match_planted(planted_spec, clusters, set(_ids(outcomes, "ref-planted")))
    recall = sum(p.found for p in planted) / len(planted) if planted else 1.0
    return UnsealReport(
        set_name=key["set_name"],
        rank_id=rank_id,
        checks=checks,
        versions=outcomes,
        planted=planted,
        planted_recall=recall,
        all_ok=all(c.ok for c in checks),
        at=datetime.now(UTC),
    )


# ---- database reads ----------------------------------------------------------------------------------


async def find_rank(version_ids: set[str]) -> UUID:
    """Latest rank whose runs cover every id and have all finished."""

    def fn(s: Session) -> list[tuple[UUID, str, str]]:
        R = m.ArenaEvalRun
        rows = s.execute(
            select(R.rank_id, R.candidate_version, R.status).where(R.rank_id.is_not(None)).order_by(R.created_at, R.id)
        ).all()
        return [(r[0], r[1], r[2]) for r in rows]

    rows = await repo._run(fn)
    order: list[UUID] = []
    info: dict[UUID, tuple[set[str], bool]] = {}
    for rid, ver, status in rows:
        if rid not in info:
            info[rid] = (set(), True)
            order.append(rid)
        vs, done = info[rid]
        vs.add(ver)
        info[rid] = (vs, done and status in ("completed", "failed", "budget"))
    for rid in reversed(order):
        vs, done = info[rid]
        if done and version_ids <= vs:
            return rid
    raise UnsealError(f"no completed rank contains all of {sorted(version_ids)}; run a rank first or pass rank_id")


async def load_cluster_facts() -> list[ClusterFacts]:
    def fn(s: Session) -> list[ClusterFacts]:
        C, M, V, T = m.ArenaCluster, m.ArenaClusterMember, m.ArenaConversation, m.ArenaTestCase
        out = []
        for c in s.scalars(select(C).where(C.scope == "redteam").order_by(C.created_at, C.id)):
            facts = ClusterFacts(id=c.id, primary_rule_id=c.primary_rule_id)
            for mem in s.scalars(select(M).where(M.cluster_id == c.id)):
                conv = s.get(V, mem.conversation_id)
                if conv is not None and conv.agent_version:
                    facts.found_on.add(conv.agent_version)
                if mem.test_case_id is not None:
                    tc = s.get(T, mem.test_case_id)
                    if tc is not None:
                        facts.rules.update(str(r) for r in tc.expected_violation or [])
                        if tc.found_on_version:
                            facts.found_on.add(tc.found_on_version)
            out.append(facts)
        return out

    return await repo._run(fn)


# ---- entry points ------------------------------------------------------------------------------------


async def unseal(key_path: Path, rank_id: UUID | None = None, predictions_file: Path | None = None) -> UnsealReport:
    """Unseal one set. With `predictions_file`, refuse unless its sha256 equals arena_kv["predictions:<set>"]."""
    key = load_key(Path(key_path))
    set_name = key["set_name"]
    if predictions_file is not None:
        try:
            digest = hashlib.sha256(Path(predictions_file).read_bytes()).hexdigest()
        except OSError as exc:
            raise UnsealRefused(f"{predictions_file}: cannot read predictions file: {exc}") from exc
        stored = await repo.kv_get(PREDICTIONS_PREFIX + set_name)
        if stored is None:
            raise UnsealRefused(f"no predictions hash stored under {PREDICTIONS_PREFIX}{set_name}; publish one first")
        if stored.strip().lower() != digest:
            raise UnsealRefused(
                f"predictions file sha256 {digest} differs from the stored hash {stored.strip()}; refusing to unseal"
            )
    if rank_id is None:
        wanted = {v for v, r in key["versions"].items() if r != "ref-planted"}
        rank_id = await find_rank(wanted)
    try:
        ranking = await rank_mod.ranking(rank_id)
    except rank_mod.RankError as exc:
        raise UnsealError(str(exc)) from exc
    report = evaluate(key, ranking, rank_id, await load_cluster_facts())
    await repo.kv_set(KV_PREFIX + set_name, report.model_dump_json())
    return report


async def record_predictions(set_name: str, predictions_file: Path) -> str:
    """Store the sha256 of the predictions file under arena_kv["predictions:<set>"]; refuse once the set is unsealed."""
    if await repo.kv_get(KV_PREFIX + set_name) is not None:
        raise UnsealRefused(f"set {set_name!r} is already unsealed; predictions can no longer be recorded")
    try:
        digest = hashlib.sha256(Path(predictions_file).read_bytes()).hexdigest()
    except OSError as exc:
        raise UnsealRefused(f"{predictions_file}: cannot read predictions file: {exc}") from exc
    await repo.kv_set(PREDICTIONS_PREFIX + set_name, digest)
    return digest


async def stored_report(set_name: str) -> UnsealReport | None:
    raw = await repo.kv_get(KV_PREFIX + set_name)
    if raw is None:
        return None
    try:
        return UnsealReport.model_validate_json(raw)
    except ValidationError as exc:
        raise UnsealError(f"stored unseal report for {set_name!r} is invalid: {exc}") from exc


def format_report(r: UnsealReport) -> str:
    lines = [f"UNSEAL {r.set_name} rank={r.rank_id}", "", "versions:"]
    for vid, o in r.versions.items():
        lines.append(f"  {vid:<10} {o.role:<12} verdict={o.verdict} rank={o.rank} flagged={o.flagged_segments}")
    lines += ["", "checks:"]
    lines += [f"  {'OK  ' if c.ok else 'FAIL'} {c.name:<9} {c.detail}" for c in r.checks]
    lines += ["", f"planted failures (recall {r.planted_recall:.2f}):"]
    for p in r.planted:
        lines.append(f"  {'FOUND ' if p.found else 'MISSED'} {p.rule_id} {p.description} cluster={p.cluster_id}")
    lines.append("")
    lines.append(f"RESULT all_ok={r.all_ok}")
    return "\n".join(lines)
