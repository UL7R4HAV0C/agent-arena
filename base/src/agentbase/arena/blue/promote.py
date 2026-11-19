"""Gated promotion of an agent version.

Flow of `promote("v1-p01", gate_result_id)`:
  1. Load the stored gate result. It must belong to this version and have status "pass"; anything else
     (fail, inconclusive, another version's result, an unknown id) is refused with 409 GATE_NOT_PASSED. The
     check and the status change happen in ONE transaction with the version row locked, so two concurrent
     promotions cannot both read "candidate" and write over each other.
  2. The version becomes "promoted" and one change_log entry records the gate result. Already promoted: the call
     is idempotent (no second log entry). Rejected or external versions cannot be promoted (409 NOT_PROMOTABLE).
  3. Earlier promoted versions of the target stay "promoted": their history is kept. The newest promoted version
     is the one `gate.default_baseline` and the loop treat as current.
  4. Red-team clusters of the target that are still open and whose member test cases are ALL "fixed" in the
     saved-case outcomes of the gate's eval run are set to status "fixed". A cluster with no member test case is
     never marked fixed, and "undetermined" or "still_open" outcomes never count.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy.orm import Session

from agentbase.arena.contracts import AgentVersion
from agentbase.arena.db import models as m
from agentbase.arena.db import repo, repo_clusters
from agentbase.arena.errors import ArenaError
from agentbase.arena.eval import saved_cases

log = logging.getLogger(__name__)


class PromoteError(ArenaError):
    """A promotion that cannot be done. Carries the HTTP status and error code the route answers with."""

    def __init__(self, message: str, *, status: int, code: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code


def _flip(version_id: str, gate_result_id: UUID):
    """The transaction body for `repo._run`; it returns (version, eval_run_id, target_id, changed)."""

    def fn(s: Session) -> tuple[AgentVersion, UUID, str, bool]:
        V = m.ArenaAgentVersion
        row = s.get(V, version_id, with_for_update=True)
        if row is None:
            raise PromoteError(f"version {version_id!r} not found", status=404, code="NOT_FOUND")
        gate = s.get(m.ArenaGateResult, gate_result_id)
        stored_status = (gate.result or {}).get("status") if gate is not None else None
        if gate is None:
            raise PromoteError(
                f"gate result {gate_result_id} not found, so version {version_id!r} has no passing gate",
                status=409,
                code="GATE_NOT_PASSED",
            )
        if gate.version != version_id:
            raise PromoteError(
                f"gate result {gate_result_id} is for version {gate.version!r}, not {version_id!r}",
                status=409,
                code="GATE_NOT_PASSED",
            )
        if stored_status != "pass" or not gate.passed:
            raise PromoteError(
                f"gate result {gate_result_id} for {version_id!r} has status {stored_status!r}, not 'pass'",
                status=409,
                code="GATE_NOT_PASSED",
            )
        if row.status == "promoted":
            return repo._version_to_model(row), gate.eval_run_id, row.target_id, False
        if row.status != "candidate":
            raise PromoteError(
                f"version {version_id!r} has status {row.status!r}; only a candidate can be promoted",
                status=409,
                code="NOT_PROMOTABLE",
            )
        row.status = "promoted"
        row.change_log = [
            *(row.change_log or []),
            {
                "event": "promoted",
                "gate_result_id": str(gate_result_id),
                "baseline_version": gate.baseline_version,
                "at": datetime.now(UTC).isoformat(),
            },
        ]
        s.flush()
        return repo._version_to_model(row), gate.eval_run_id, row.target_id, True

    return fn


async def fixed_cluster_ids(target_id: str, eval_run_id: UUID) -> list[UUID]:
    """Open red-team clusters of the target whose member test cases are all 'fixed' in the run's saved-case outcomes."""
    states = {o.test_case_id: o.state for o in await saved_cases.outcomes(eval_run_id)}
    found = await repo_clusters.list_clusters(scope="redteam", target_id=target_id, status="open")
    return [
        c.id
        for c in found
        if c.member_test_case_ids and all(states.get(tc) == "fixed" for tc in c.member_test_case_ids)
    ]


async def promote(version_id: str, gate_result_id: UUID) -> AgentVersion:
    """Promote a candidate version after a passing gate for that same version. See the module docstring."""
    version, eval_run_id, target_id, changed = await repo._run(_flip(version_id, gate_result_id))
    if changed:
        try:
            for cid in await fixed_cluster_ids(target_id, eval_run_id):
                await repo_clusters.set_status(cid, "fixed")
        except ArenaError:
            # The promotion itself is committed; a failed cluster update is logged, never undone.
            log.exception("promoted %s but could not mark fixed clusters", version_id)
    return version


__all__ = ["PromoteError", "fixed_cluster_ids", "promote"]
