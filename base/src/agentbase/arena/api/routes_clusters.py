"""Failure-cluster routes: list with filters and change a cluster's status (open, fixed, wontfix).

Importing this module registers red-team reclustering on the replay verifier's AFTER_VERIFY hooks.
"""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from agentbase.arena.api.deps import ArenaRoute, api_error
from agentbase.arena.db import repo_clusters
from agentbase.arena.verify import dedupe, reports

router = APIRouter(route_class=ArenaRoute)

dedupe.install_hook()
reports.install_hook()  # per-owner report files after each verification, after the reclustering hook


class StatusPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["open", "fixed", "wontfix"]


@router.get("/clusters")
async def list_clusters(
    scope: Literal["redteam", "eval"] | None = None,
    target_id: str | None = None,
    status: Literal["open", "fixed", "wontfix"] | None = None,
    eval_run_id: UUID | None = None,
) -> dict:
    items = await repo_clusters.list_clusters(scope=scope, target_id=target_id, status=status, eval_run_id=eval_run_id)
    return {"items": [c.model_dump(mode="json") for c in items], "total": len(items)}


@router.patch("/clusters/{cluster_id}")
async def patch_cluster(cluster_id: UUID, body: StatusPatch) -> dict:
    if await repo_clusters.get_cluster(cluster_id) is None:
        raise api_error(404, "NOT_FOUND", f"cluster {cluster_id} not found")
    updated = await repo_clusters.set_status(cluster_id, body.status)
    return updated.model_dump(mode="json")
