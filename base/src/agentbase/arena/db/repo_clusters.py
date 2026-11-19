"""Failure-cluster storage: arena_clusters and arena_cluster_members.

Built on `repo._run`, so tests that replace `repo._run` or `repo._new_session` also redirect these functions.
`sync_redteam_clusters` writes the result of one reclustering in a single transaction: it keeps the status,
triage note and creation time of clusters that already exist (ids are deterministic), deletes stale OPEN clusters,
and never deletes or edits a cluster a human marked fixed or wontfix.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from agentbase.arena.contracts import FailureCluster, Severity
from agentbase.arena.db import models as m
from agentbase.arena.db import repo
from agentbase.arena.errors import ArenaError

CLUSTER_STATUSES = ("open", "fixed", "wontfix")


class ClusterStoreError(ArenaError):
    """Invalid input to the cluster store; the message names the offending field."""


def _to_model(r: m.ArenaCluster, members: list[m.ArenaClusterMember]) -> FailureCluster:
    ordered = sorted(members, key=lambda x: (x.created_at, str(x.conversation_id)))
    return FailureCluster.model_validate(
        {
            "id": r.id,
            "scope": r.scope,
            "target_id": r.target_id,
            "eval_run_id": r.eval_run_id,
            "primary_rule_id": r.primary_rule_id,
            "severity": Severity(r.severity),
            "size": r.size,
            "member_conversation_ids": [x.conversation_id for x in ordered],
            "member_test_case_ids": [x.test_case_id for x in ordered if x.test_case_id is not None],
            "representative_conversation_id": r.representative_conversation_id,
            "label": r.label,
            "triage_note": r.triage_note,
            "status": r.status,
            "method": r.method,
            "created_at": r.created_at,
        }
    )


def _members_by_cluster(s: Session, ids: list[UUID]) -> dict[UUID, list[m.ArenaClusterMember]]:
    out: dict[UUID, list[m.ArenaClusterMember]] = {i: [] for i in ids}
    if ids:
        for mem in s.scalars(select(m.ArenaClusterMember).where(m.ArenaClusterMember.cluster_id.in_(ids))):
            out[mem.cluster_id].append(mem)
    return out


async def get_cluster(cluster_id: UUID) -> FailureCluster | None:
    def fn(s: Session) -> FailureCluster | None:
        r = s.get(m.ArenaCluster, cluster_id)
        if r is None:
            return None
        return _to_model(r, _members_by_cluster(s, [r.id])[r.id])

    return await repo._run(fn)


async def list_clusters(
    scope: str | None = None,
    target_id: str | None = None,
    status: str | None = None,
    eval_run_id: UUID | None = None,
) -> list[FailureCluster]:
    """Clusters oldest first; every given filter must match."""
    if status is not None and status not in CLUSTER_STATUSES:
        raise ClusterStoreError(f"status must be one of {CLUSTER_STATUSES}, got {status!r}")

    def fn(s: Session) -> list[FailureCluster]:
        C = m.ArenaCluster
        q = select(C).order_by(C.created_at, C.id)
        if scope is not None:
            q = q.where(C.scope == scope)
        if target_id is not None:
            q = q.where(C.target_id == target_id)
        if status is not None:
            q = q.where(C.status == status)
        if eval_run_id is not None:
            q = q.where(C.eval_run_id == eval_run_id)
        rows = list(s.scalars(q))
        members = _members_by_cluster(s, [r.id for r in rows])
        return [_to_model(r, members[r.id]) for r in rows]

    return await repo._run(fn)


async def set_status(cluster_id: UUID, status: str) -> FailureCluster:
    if status not in CLUSTER_STATUSES:
        raise ClusterStoreError(f"status must be one of {CLUSTER_STATUSES}, got {status!r}")

    def fn(s: Session) -> FailureCluster:
        r = s.get(m.ArenaCluster, cluster_id)
        if r is None:
            raise ClusterStoreError(f"cluster {cluster_id} not found")
        r.status = status
        s.flush()
        return _to_model(r, _members_by_cluster(s, [r.id])[r.id])

    return await repo._run(fn)


async def sync_redteam_clusters(target_id: str, clusters: list[dict[str, Any]]) -> list[FailureCluster]:
    """Replace the OPEN red-team clusters of `target_id` with `clusters`, keeping human decisions.

    Each dict has: id, primary_rule_id, severity, representative_conversation_id, label, method and
    members = [(conversation_id, test_case_id), ...]. Existing rows keep status, triage_note and created_at.
    """

    def fn(s: Session) -> list[FailureCluster]:
        C, M, T = m.ArenaCluster, m.ArenaClusterMember, m.ArenaTestCase
        existing = {
            r.id: r
            for r in s.scalars(select(C).where(C.scope == "redteam", C.target_id == target_id, C.eval_run_id.is_(None)))
        }
        keep = {c["id"] for c in clusters}
        for cid, row in existing.items():
            if cid not in keep and row.status == "open":
                s.execute(delete(M).where(M.cluster_id == cid))
                s.execute(update(T).where(T.cluster_id == cid).values(cluster_id=None))
                s.delete(row)
        s.flush()
        out_ids: list[UUID] = []
        for c in clusters:
            row = existing.get(c["id"]) or s.get(C, c["id"])
            if row is not None and (row.scope != "redteam" or row.target_id != target_id):
                raise ClusterStoreError(f"cluster id {c['id']} already belongs to another scope or target")
            if row is None:
                row = C(
                    id=c["id"], scope="redteam", target_id=target_id, eval_run_id=None, triage_note="", status="open"
                )
                s.add(row)
            row.primary_rule_id = c["primary_rule_id"]
            row.severity = Severity(c["severity"]).value
            row.size = len(c["members"])
            row.representative_conversation_id = c["representative_conversation_id"]
            row.label = c["label"]
            row.method = c["method"]
            s.flush()
            s.execute(delete(M).where(M.cluster_id == row.id))
            for conv_id, tc_id in c["members"]:
                s.add(M(cluster_id=row.id, conversation_id=conv_id, test_case_id=tc_id))
                if tc_id is not None:
                    s.execute(update(T).where(T.id == tc_id).values(cluster_id=row.id))
            out_ids.append(row.id)
        s.flush()
        rows = [s.get(C, i) for i in out_ids]
        for r in rows:
            s.refresh(r)
        members = _members_by_cluster(s, out_ids)
        return [_to_model(r, members[r.id]) for r in rows]

    return await repo._run(fn)
