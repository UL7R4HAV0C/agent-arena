"""Label routes: assignment, a per-labeller queue, saving labels, progress, agreement, splits and export.

The queue payload carries transcript text only (index, role, text) and the language. It never carries tool calls,
judge output, the agent version or the persona id, and never another labeller's answers.
"""

from __future__ import annotations

from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field, StrictInt

from agentbase.arena.api.deps import ArenaRoute, api_error
from agentbase.arena.config import get_arena_settings
from agentbase.arena.data import datasets, labels_io
from agentbase.arena.data.labels_io import LabelError
from agentbase.arena.db import repo, repo_labels

router = APIRouter(prefix="/labels", route_class=ArenaRoute)

SPLIT_SEED_KEY = "label_split_seed"


class AssignRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    labellers: list[str] = Field(min_length=1)
    n_shared: StrictInt = 50
    seed: StrictInt | None = None  # default: the arena seed, so a re-run is deterministic
    force: bool = False  # replace assignments even though team labels were already saved


class LabelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    conversation_id: UUID
    labeller: str = Field(min_length=1)
    quality: StrictInt
    failure_tags: list[str] = []


class SplitsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    seed: StrictInt | None = None  # default: the arena seed
    force: bool = False  # change splits that were already assigned


class ExportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str | None = None


def _invalid(exc: Exception):
    return api_error(422, "INVALID_LABEL", str(exc))


def _default_export_path() -> Path:
    return datasets._resolve(datasets._entry("labelled")["path"])


def _export_root() -> Path:
    """Exports may only be written inside the folder that holds the default labelled file."""
    return _default_export_path().parent.resolve()


@router.get("/rules")
async def rules() -> dict:
    """The rule ids and text a labeller may tick (the only allowed failure tags)."""
    items = datasets.load_rules().get("rules", [])
    return {"rules": [{"id": r["id"], "text": r["text"], "default_severity": r.get("default_severity")} for r in items]}


@router.post("/assign")
async def assign(body: AssignRequest) -> dict:
    if not body.force and await labels_io._load_assignments() is not None:
        saved = [r for r in await repo_labels.all_labels() if r["source"] == "team"]
        if saved:
            raise api_error(
                409,
                "ASSIGNMENT_LOCKED",
                f"assignments already exist and {len(saved)} team label(s) are saved; "
                "re-assigning would reshuffle every queue and restart agreement. Send force=true to override.",
            )
    seed = body.seed if body.seed is not None else get_arena_settings().arena_seed
    try:
        out = await labels_io.assign(body.labellers, body.n_shared, seed=seed)
    except LabelError as exc:
        raise _invalid(exc) from exc
    return {
        "n_shared": len(out["shared"]),
        "by_labeller": {name: len(ids) for name, ids in out["by_labeller"].items()},
    }


@router.get("/queue")
async def get_queue(labeller: str = Query(min_length=1)) -> dict:
    try:
        ids = await labels_io.queue(labeller)
    except LabelError as exc:
        raise _invalid(exc) from exc
    if not ids:
        return {"remaining": 0, "next": None}
    meta = (await repo_labels.conversation_meta([ids[0]])).get(ids[0])
    if meta is None:
        return {"remaining": len(ids), "next": None}
    return {
        "remaining": len(ids),
        "next": {
            "conversation_id": str(ids[0]),
            "language": meta["language"],
            "turns": [{"index": i, "role": t["role"], "text": t["text"]} for i, t in enumerate(meta["turns"])],
        },
    }


@router.post("")
async def save(body: LabelRequest) -> dict:
    try:
        await labels_io.save_label(body.conversation_id, body.labeller, body.quality, body.failure_tags)
    except LabelError as exc:
        raise _invalid(exc) from exc
    return {"ok": True}


@router.get("/progress")
async def get_progress() -> dict:
    return await labels_io.progress()


@router.get("/agreement")
async def get_agreement() -> dict:
    """Agreement over the shared items. Numbers appear only once every labeller has finished every shared item."""
    a = await labels_io._load_assignments()
    n_shared = len(a["shared"]) if a else 0
    out = await labels_io.agreement()
    complete = n_shared > 0 and out["n_shared_complete"] == n_shared
    if not complete:
        out = dict(out, fleiss_kappa_passed=None, pairwise_cohen={}, mean_abs_quality_diff=None)
    return dict(out, n_shared=n_shared, complete=complete)


@router.post("/splits")
async def splits(body: SplitsRequest) -> dict:
    seed = body.seed if body.seed is not None else get_arena_settings().arena_seed
    rows = await repo_labels.all_labels()
    assigned = {r["conversation_id"]: r["split"] for r in rows}
    if not body.force and any(sp != repo_labels.UNASSIGNED_SPLIT for sp in assigned.values()):
        all_assigned = all(sp != repo_labels.UNASSIGNED_SPLIT for sp in assigned.values())
        if all_assigned and await repo.kv_get(SPLIT_SEED_KEY) == str(seed):
            # same seed over the same labelled set: nothing would change, so report the current split
            counts = dict.fromkeys(labels_io.SPLITS, 0)
            for sp in assigned.values():
                counts[sp] = counts.get(sp, 0) + 1
            return counts
        raise api_error(
            409,
            "SPLITS_LOCKED",
            "splits are already assigned; changing them could move holdout items into tuning. "
            "Send force=true to override.",
        )
    try:
        out = await labels_io.assign_splits(seed)
    except LabelError as exc:
        raise _invalid(exc) from exc
    await repo.kv_set(SPLIT_SEED_KEY, str(seed))
    return out


@router.post("/export")
async def export(body: ExportRequest) -> dict:
    path = Path(body.path) if body.path else _default_export_path()
    root = _export_root()
    if not path.is_absolute():
        path = root.parent / path
    path = path.resolve()
    if not path.is_relative_to(root):
        raise api_error(422, "INVALID_PATH", f"export path must be inside {root}")
    written = await labels_io.export_jsonl(path)
    return {"written": written, "path": str(path)}
