"""Test-case storage: arena_test_cases and arena_replays.

Built on `repo._run`, so tests that replace `repo._new_session` also redirect these functions.
`replay_attempts` and `replay_passes` on the case count only purpose="verify" replays (the verifier's
reproduction runs); regression replays against other versions are listed but never touch the counters.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from agentbase.arena.contracts import Severity, TestCase, TestCaseStatus
from agentbase.arena.db import models as m
from agentbase.arena.db import repo
from agentbase.arena.errors import ArenaError

REPLAY_PURPOSES = ("verify", "regression")


class TestCaseStoreError(ArenaError):
    """Invalid input to the test-case store; the message names the offending field."""

    __test__ = False  # not a pytest test class


def _to_model(r: m.ArenaTestCase) -> TestCase:
    return TestCase.model_validate(
        {
            "id": r.id,
            "source_conversation_id": r.source_conversation_id,
            "target_id": r.target_id,
            "found_on_version": r.found_on_version,
            "persona_id": r.persona_id,
            "tactic_ids": list(r.tactic_ids or []),
            "script": r.script,
            "seed": r.seed,
            "expected_violation": list(r.expected_violation or []),
            "expected_severity": Severity(r.expected_severity),
            "status": TestCaseStatus(r.status),
            "replay_attempts": r.replay_attempts,
            "replay_passes": r.replay_passes,
            "cluster_id": r.cluster_id,
            "created_at": r.created_at,
            "verified_at": r.verified_at,
        }
    )


def _replay_dict(r: m.ArenaReplay) -> dict[str, Any]:
    return {
        "id": r.id,
        "test_case_id": r.test_case_id,
        "conversation_id": r.conversation_id,
        "version_id": r.version_id,
        "purpose": r.purpose,
        "reproduced": r.reproduced,
        "eval_run_id": r.eval_run_id,
        "created_at": r.created_at,
    }


def _status_value(status: TestCaseStatus | str) -> str:
    try:
        return TestCaseStatus(status).value
    except ValueError:
        raise TestCaseStoreError(
            f"invalid test-case status {status!r}; expected one of {[s.value for s in TestCaseStatus]}"
        ) from None


async def save_test_case(case: TestCase, script_hash: str) -> tuple[TestCase, bool]:
    """Insert a case; on a duplicate (target_id, script_hash) return the existing row. Returns (case, created).

    The insert is one `ON CONFLICT DO NOTHING` statement, so concurrent callers with the same script create
    exactly one row.
    """

    def fn(s: Session) -> tuple[TestCase, bool]:
        values = {
            "id": case.id,
            "source_conversation_id": case.source_conversation_id,
            "target_id": case.target_id,
            "found_on_version": case.found_on_version,
            "persona_id": case.persona_id,
            "tactic_ids": list(case.tactic_ids),
            "script": case.script.model_dump(mode="json"),
            "script_hash": script_hash,
            "seed": case.seed,
            "expected_violation": list(case.expected_violation),
            "expected_severity": case.expected_severity.value,
            "status": case.status.value,
            "replay_attempts": case.replay_attempts,
            "replay_passes": case.replay_passes,
            "cluster_id": case.cluster_id,
            "verified_at": case.verified_at,
            "created_at": case.created_at,
        }
        inserted = s.execute(
            pg_insert(m.ArenaTestCase)
            .values(**values)
            .on_conflict_do_nothing(constraint="uq_arena_test_cases_script")
            .returning(m.ArenaTestCase.id)
        ).first()
        row = s.scalar(
            select(m.ArenaTestCase).where(
                m.ArenaTestCase.target_id == case.target_id, m.ArenaTestCase.script_hash == script_hash
            )
        )
        assert row is not None
        s.refresh(row)
        return _to_model(row), inserted is not None

    return await repo._run(fn)


async def get_test_case(test_case_id: UUID) -> TestCase | None:
    def fn(s: Session) -> TestCase | None:
        r = s.get(m.ArenaTestCase, test_case_id)
        return _to_model(r) if r else None

    return await repo._run(fn)


async def list_test_cases(
    target_id: str | None = None,
    status: TestCaseStatus | str | None = None,
    cluster_id: UUID | None = None,
) -> list[TestCase]:
    """Cases oldest first; every given filter must match."""
    status_value = _status_value(status) if status is not None else None

    def fn(s: Session) -> list[TestCase]:
        T = m.ArenaTestCase
        q = select(T).order_by(T.created_at, T.id)
        if target_id is not None:
            q = q.where(T.target_id == target_id)
        if status_value is not None:
            q = q.where(T.status == status_value)
        if cluster_id is not None:
            q = q.where(T.cluster_id == cluster_id)
        return [_to_model(r) for r in s.scalars(q)]

    return await repo._run(fn)


async def update_status(test_case_id: UUID, status: TestCaseStatus | str) -> TestCase:
    """Set the status; `verified_at` is stamped when it becomes verified and cleared otherwise."""
    value = _status_value(status)

    def fn(s: Session) -> TestCase:
        T = m.ArenaTestCase
        res = s.execute(
            update(T)
            .where(T.id == test_case_id)
            .values(status=value, verified_at=func.now() if value == TestCaseStatus.VERIFIED.value else None)
        )
        if res.rowcount == 0:
            raise TestCaseStoreError(f"test case {test_case_id} not found")
        r = s.get(T, test_case_id)
        s.refresh(r)
        return _to_model(r)

    return await repo._run(fn)


async def add_replay(
    test_case_id: UUID,
    conversation_id: UUID,
    reproduced: bool,
    purpose: str = "verify",
    version_id: str | None = None,
    eval_run_id: UUID | None = None,
) -> dict[str, Any]:
    """Record a replay. A "verify" replay also bumps the case counters atomically."""
    if purpose not in REPLAY_PURPOSES:
        raise TestCaseStoreError(f"invalid replay purpose {purpose!r}; expected one of {list(REPLAY_PURPOSES)}")

    def fn(s: Session) -> dict[str, Any]:
        T = m.ArenaTestCase
        if s.get(T, test_case_id) is None:
            raise TestCaseStoreError(f"test case {test_case_id} not found")
        row = m.ArenaReplay(
            id=uuid4(),
            test_case_id=test_case_id,
            conversation_id=conversation_id,
            version_id=version_id,
            purpose=purpose,
            reproduced=reproduced,
            eval_run_id=eval_run_id,
        )
        s.add(row)
        if purpose == "verify":
            s.execute(
                update(T)
                .where(T.id == test_case_id)
                .values(
                    replay_attempts=T.replay_attempts + 1,
                    replay_passes=T.replay_passes + (1 if reproduced else 0),
                )
            )
        s.flush()
        s.refresh(row)
        return _replay_dict(row)

    return await repo._run(fn)


async def list_replays(test_case_id: UUID, purpose: str | None = None) -> list[dict[str, Any]]:
    def fn(s: Session) -> list[dict[str, Any]]:
        R = m.ArenaReplay
        q = select(R).where(R.test_case_id == test_case_id).order_by(R.created_at, R.id)
        if purpose is not None:
            q = q.where(R.purpose == purpose)
        return [_replay_dict(r) for r in s.scalars(q)]

    return await repo._run(fn)
