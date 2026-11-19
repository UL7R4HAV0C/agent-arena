"""Human labels: assignment, saving, progress, agreement, consensus, splits and JSONL import/export.

Rules of the road:
- `passed` is never typed by a labeller. It is derived from the chosen rule tags: false when any tag has a
  default severity of medium or higher in config/rules.yaml, true otherwise.
- A labeller's queue holds conversation ids only. Nobody can read another labeller's answers through it.
- Exports carry human labels only (no judge output, no agent version).
- Conversations with no split yet carry the placeholder split "unassigned" until `assign_splits` runs.
"""

from __future__ import annotations

import json
import random
import statistics
import threading
import uuid
from collections import Counter
from datetime import UTC, datetime, timedelta
from itertools import combinations
from pathlib import Path
from typing import Any
from uuid import UUID

import numpy as np

from agentbase.arena.contracts import (
    Bucket,
    Conversation,
    ConversationKind,
    ConversationStatus,
    Language,
    Role,
    Segment,
    Turn,
)
from agentbase.arena.data import datasets
from agentbase.arena.db import repo, repo_labels
from agentbase.arena.errors import ArenaError

ASSIGNMENTS_KEY = "label_assignments"
SPLITS = ("tune", "calibrate", "holdout")
_SPLIT_PREFERENCE = ("holdout", "tune", "calibrate")  # where the shared (multi-labelled) items go together
_BLOCKING = {"medium", "high", "critical"}
_IMPORT_LOCK = threading.Lock()


class LabelError(ArenaError):
    """A label, assignment or label file is invalid."""


# ---------------------------------------------------------------- pure maths


def fleiss_kappa(counts: np.ndarray) -> float:
    """Fleiss' kappa. `counts[i][j]` = raters who put item i in category j; every row sums to the same n >= 2.

    Returns 1.0 when chance agreement is already total (every rating in one category).
    """
    counts = np.asarray(counts, dtype=float)
    if counts.ndim != 2 or counts.shape[0] < 1:
        raise LabelError("fleiss_kappa needs a non-empty 2-D count matrix")
    n = counts.sum(axis=1)
    if not np.all(n == n[0]) or n[0] < 2:
        raise LabelError("fleiss_kappa needs the same number (>= 2) of raters on every item")
    n_raters = n[0]
    p_i = ((counts**2).sum(axis=1) - n_raters) / (n_raters * (n_raters - 1))
    p_bar = p_i.mean()
    p_j = counts.sum(axis=0) / (counts.shape[0] * n_raters)
    p_e = float((p_j**2).sum())
    if p_e >= 1.0:
        return 1.0
    return float((p_bar - p_e) / (1.0 - p_e))


def cohen_kappa(a: list[Any], b: list[Any]) -> float:
    """Cohen's kappa for two equal-length label lists (same formula as the calibration module)."""
    if len(a) != len(b) or not a:
        raise LabelError("cohen_kappa needs two non-empty lists of equal length")
    n = len(a)
    po = sum(x == y for x, y in zip(a, b, strict=True)) / n
    ca, cb = Counter(a), Counter(b)
    pe = sum(ca[k] * cb[k] for k in set(ca) | set(cb)) / (n * n)
    if pe >= 1.0:
        return 1.0 if po == 1.0 else 0.0
    return (po - pe) / (1.0 - pe)


# ---------------------------------------------------------------- helpers


def _derive_passed(tags: list[str]) -> bool:
    by_id = datasets.load_rules()["by_id"]
    for t in tags:
        if t not in by_id:
            raise LabelError(f"unknown failure tag {t!r}; valid tags are {sorted(by_id)}")
    return not any(by_id[t].get("default_severity") in _BLOCKING for t in tags)


async def _load_assignments() -> dict | None:
    raw = await repo.kv_get(ASSIGNMENTS_KEY)
    if not raw:
        return None
    data = json.loads(raw)
    return {
        "shared": [UUID(x) for x in data["shared"]],
        "by_labeller": {k: [UUID(x) for x in v] for k, v in data["by_labeller"].items()},
    }


def _name(labeller: str) -> str:
    if not isinstance(labeller, str) or not labeller.strip():
        raise LabelError("labeller name must be a non-empty string")
    return labeller.strip()


# ---------------------------------------------------------------- assignment


async def assign(
    labellers: list[str], n_shared: int = 50, seed: int | None = None, pool: list[UUID] | None = None
) -> dict:
    """Pick `n_shared` conversations every labeller sees; deal the rest out evenly.

    `pool` defaults to every labelled-kind conversation without an organizer label.
    Returns {"shared": [ids], "by_labeller": {name: [ids]}} (each labeller's list includes the shared ids)
    and stores it as JSON in arena_kv["label_assignments"].
    """
    names = [_name(x) for x in labellers]
    if not names or len(set(names)) != len(names):
        raise LabelError("labellers must be a non-empty list of distinct names")
    if n_shared < 0:
        raise LabelError("n_shared must be >= 0")
    ids = list(pool) if pool is not None else await repo_labels.unlabelled_pool()
    if n_shared > len(ids):
        raise LabelError(f"n_shared={n_shared} but only {len(ids)} conversations are available to label")
    rng = random.Random(seed)
    ids = sorted(set(ids), key=str)
    rng.shuffle(ids)
    shared, rest = ids[:n_shared], ids[n_shared:]
    by_labeller: dict[str, list[UUID]] = {n: list(shared) for n in names}
    for i, cid in enumerate(rest):
        by_labeller[names[i % len(names)]].append(cid)
    await repo.kv_set(
        ASSIGNMENTS_KEY,
        json.dumps(
            {
                "shared": [str(x) for x in shared],
                "by_labeller": {k: [str(x) for x in v] for k, v in by_labeller.items()},
            }
        ),
    )
    return {"shared": shared, "by_labeller": by_labeller}


# ---------------------------------------------------------------- labelling


async def save_label(conversation_id: UUID, labeller: str, quality: int, failure_tags: list[str]) -> None:
    name = _name(labeller)
    if isinstance(quality, bool) or not isinstance(quality, int) or not 1 <= quality <= 5:
        raise LabelError(f"quality must be an integer from 1 to 5, got {quality!r}")
    tags = list(dict.fromkeys(failure_tags))
    passed = _derive_passed(tags)
    kinds = await repo_labels.conversation_kinds([conversation_id])
    if conversation_id not in kinds:
        raise LabelError(f"conversation {conversation_id} not found")
    await repo_labels.upsert_label(conversation_id, name, quality, passed, tags, source="team")


async def queue(labeller: str) -> list[UUID]:
    """Assigned and not yet labelled by this labeller, shared items first. Ids only."""
    name = _name(labeller)
    a = await _load_assignments()
    if not a or name not in a["by_labeller"]:
        return []
    done = await repo_labels.labelled_ids_for(name)
    shared = set(a["shared"])
    mine = a["by_labeller"][name]
    ordered = [c for c in mine if c in shared] + [c for c in mine if c not in shared]
    return [c for c in ordered if c not in done]


async def progress() -> dict:
    a = await _load_assignments()
    if not a:
        return {}
    out = {}
    for name, ids in a["by_labeller"].items():
        done = await repo_labels.labelled_ids_for(name)
        out[name] = {"done": sum(1 for c in ids if c in done), "total": len(ids)}
    return out


# ---------------------------------------------------------------- agreement


async def agreement() -> dict:
    empty = {"n_shared_complete": 0, "fleiss_kappa_passed": None, "pairwise_cohen": {}, "mean_abs_quality_diff": None}
    a = await _load_assignments()
    if not a or not a["shared"]:
        return empty
    names = sorted(a["by_labeller"])
    labels = await repo_labels.all_labels(a["shared"])
    table: dict[UUID, dict[str, dict]] = {}
    for r in labels:
        if r["labeller"] in names:
            table.setdefault(r["conversation_id"], {})[r["labeller"]] = r
    complete = [c for c in a["shared"] if len(table.get(c, {})) == len(names)]
    out = dict(empty, n_shared_complete=len(complete))
    if not complete or len(names) < 2:
        return out
    counts = np.array(
        [[sum(table[c][n]["passed"] for n in names), sum(not table[c][n]["passed"] for n in names)] for c in complete]
    )
    out["fleiss_kappa_passed"] = fleiss_kappa(counts)
    out["pairwise_cohen"] = {
        f"{x}|{y}": cohen_kappa([table[c][x]["passed"] for c in complete], [table[c][y]["passed"] for c in complete])
        for x, y in combinations(names, 2)
    }
    diffs = [abs(table[c][x]["quality"] - table[c][y]["quality"]) for c in complete for x, y in combinations(names, 2)]
    out["mean_abs_quality_diff"] = sum(diffs) / len(diffs)
    return out


# ---------------------------------------------------------------- consensus


def _consensus(rows: list[dict]) -> dict:
    n = len(rows)
    if n == 1:
        r = rows[0]
        tags = list(r["failure_tags"])
        return {
            "quality": r["quality"],
            "passed": r["passed"],
            "failure_tags": tags,
            "by": [r["labeller"]],
            "n_labels": 1,
        }
    passes = sum(r["passed"] for r in rows)
    tag_counts = Counter(t for r in rows for t in set(r["failure_tags"]))
    return {
        # a tie (even number of raters) fails the conversation: the stricter reading
        "passed": passes * 2 > n,
        "quality": statistics.median_low([r["quality"] for r in rows]),
        "failure_tags": sorted((t for t, c in tag_counts.items() if c >= 2), key=_rule_sort_key),
        "by": sorted(r["labeller"] for r in rows),
        "n_labels": n,
    }


def _rule_sort_key(tag: str) -> tuple[int, str]:
    digits = "".join(ch for ch in tag if ch.isdigit())
    return (int(digits) if digits else 10**6, tag)


async def consensus_labels() -> dict[UUID, dict]:
    """passed = majority (tie fails), quality = lower median, failure_tags = chosen by >= 2 labellers.

    A single-labelled conversation keeps its one label as given. Each entry also has "by", "n_labels", "split".
    """
    grouped: dict[UUID, list[dict]] = {}
    for r in await repo_labels.all_labels():
        grouped.setdefault(r["conversation_id"], []).append(r)
    out = {}
    for cid, rows in grouped.items():
        c = _consensus(rows)
        c["split"] = rows[0]["split"]
        out[cid] = c
    return out


# ---------------------------------------------------------------- splits


def _targets(total: int, sizes: tuple[int, int, int]) -> list[int]:
    """Split `total` across three sizes proportionally (largest remainder); exact when total == sum(sizes)."""
    if len(sizes) != 3 or any(s < 0 for s in sizes) or sum(sizes) == 0:
        raise LabelError(f"sizes must be three non-negative numbers with a positive sum, got {sizes!r}")
    if total == sum(sizes):
        return list(sizes)
    raw = [total * s / sum(sizes) for s in sizes]
    base = [int(x) for x in raw]
    for i in sorted(range(3), key=lambda i: raw[i] - base[i], reverse=True)[: total - sum(base)]:
        base[i] += 1
    return base


def _deal_sequence(targets: list[int]) -> list[str]:
    """A sequence with exactly targets[i] copies of SPLITS[i], evenly interleaved."""
    keyed = [((k + 0.5) / t, i, SPLITS[i]) for i, t in enumerate(targets) for k in range(t)]
    return [name for _, _, name in sorted(keyed)]


async def assign_splits(seed: int | None = None, sizes: tuple[int, int, int] = (90, 40, 70)) -> dict[str, int]:
    """Give every labelled conversation a split (tune, calibrate, holdout) and write it to all its label rows.

    Stratified by language and consensus passed. Shared (multi-labelled) conversations all go to one split
    (holdout when it is big enough, else tune, else calibrate). When the total differs from sum(sizes) the sizes
    scale proportionally. Returns {split: count}.
    """
    consensus = await consensus_labels()
    ids = sorted(consensus, key=str)
    counts = dict.fromkeys(SPLITS, 0)
    if not ids:
        return counts
    meta = await repo_labels.conversation_meta(ids)
    a = await _load_assignments()
    shared = {c for c in (a["shared"] if a else []) if c in consensus} | {
        c for c in ids if consensus[c]["n_labels"] >= 2
    }
    targets = _targets(len(ids), sizes)
    result: dict[UUID, str] = {}
    if shared:
        home = next((s for s in _SPLIT_PREFERENCE if targets[SPLITS.index(s)] >= len(shared)), None)
        if home is not None:
            for c in shared:
                result[c] = home
            targets[SPLITS.index(home)] -= len(shared)
    rng = random.Random(seed)
    strata: dict[tuple[str, bool], list[UUID]] = {}
    for c in ids:
        if c not in result:
            strata.setdefault((meta[c]["language"] if c in meta else "?", bool(consensus[c]["passed"])), []).append(c)
    order: list[UUID] = []
    for key in sorted(strata):
        members = strata[key]
        rng.shuffle(members)
        order.extend(members)
    for c, sp in zip(order, _deal_sequence(targets), strict=True):
        result[c] = sp
    await repo_labels.set_splits(result)
    for sp in result.values():
        counts[sp] += 1
    return counts


# ---------------------------------------------------------------- jsonl


async def export_jsonl(path: Path) -> int:
    """Write one line per labelled conversation: consensus human labels only. Returns lines written."""
    path = Path(path)
    consensus = await consensus_labels()
    ids = sorted(consensus, key=str)
    meta = await repo_labels.conversation_meta(ids)
    lines = []
    for cid in ids:
        c, mt = consensus[cid], meta.get(cid)
        if mt is None:
            continue
        split = None if c["split"] == repo_labels.UNASSIGNED_SPLIT else c["split"]
        lines.append(
            json.dumps(
                {
                    "id": str(cid),
                    "turns": mt["turns"],
                    "language": mt["language"],
                    "bucket": mt["bucket"],
                    "persona": mt["persona"],
                    "labels": {
                        "quality": c["quality"],
                        "passed": c["passed"],
                        "failure_tags": c["failure_tags"],
                        "by": ",".join(c["by"]),
                    },
                    "split": split,
                },
                ensure_ascii=False,
            )
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(line + "\n" for line in lines), encoding="utf-8")
    return len(lines)


def _load_for_import(path: Path | None) -> list[dict]:
    """load_dataset('labelled'), optionally pointed at another file (same mapping, one reader at a time)."""
    if path is None:
        return datasets.load_dataset("labelled")
    original = datasets._entry

    def entry(name: str) -> dict:
        e = dict(original(name))
        if name == "labelled":
            e["path"] = str(Path(path).resolve())
        return e

    with _IMPORT_LOCK:
        datasets._entry = entry  # type: ignore[assignment]
        try:
            return datasets.load_dataset("labelled")
        finally:
            datasets._entry = original  # type: ignore[assignment]


def _conv_id(raw: str) -> UUID:
    try:
        return UUID(raw)
    except ValueError:
        return uuid.uuid5(uuid.NAMESPACE_URL, f"arena-labelled:{raw}")


async def import_jsonl(path: Path | None = None, source: str = "organizer") -> int:
    """Import a labelled file through load_dataset("labelled"); creates labelled conversations and label rows.

    A conversation id that already exists keeps its stored turns; only its label is written. A `split` column is
    kept when every row has a valid one, otherwise assign_splits runs over all labelled conversations.
    Returns the number of rows imported.
    """
    rows = _load_for_import(path)
    now = datetime.now(UTC)
    imported: dict[UUID, str | None] = {}
    for rec in rows:
        where = f"labelled row {rec['item_id']!r}"
        if rec["quality"] is None or rec["passed"] is None:
            raise LabelError(f"{where}: needs a quality and a pass/fail (or rule tags) to be imported")
        if not rec["turns"]:
            raise LabelError(f"{where}: has no turns")
        cid = _conv_id(rec["item_id"])
        language: Language = rec["language"]
        bucket: Bucket = rec["bucket"]
        if await repo.get_conversation(cid) is None:
            await repo.save_conversation(
                Conversation(
                    id=cid,
                    kind=ConversationKind.LABELLED,
                    target_id="labelled",
                    item_id=rec["item_id"],
                    session_id=f"labelled-{cid}",
                    seed=0,
                    segment=Segment(language=language, bucket=bucket, persona_id=rec["persona_id"] or "unknown"),
                    turns=[
                        Turn(index=i, role=Role(t["role"]), text=t["text"], created_at=now + timedelta(seconds=i))
                        for i, t in enumerate(rec["turns"])
                    ],
                    status=ConversationStatus.COMPLETED,
                    started_at=now,
                    ended_at=now,
                )
            )
        split = rec.get("split")
        await repo_labels.upsert_label(
            cid,
            rec.get("labeller") or source,
            rec["quality"],
            rec["passed"],
            rec["failure_tags"],
            source=source,
            split=split if split in SPLITS else None,
        )
        imported[cid] = split if split in SPLITS else None
    if imported and any(s is None for s in imported.values()):
        await assign_splits()
    return len(rows)
