"""Test-case routes: list, detail, replay, NDJSON export of verified cases.

`POST /testcases/{id}/replay` with no version_id re-runs verification on the version the failure was found on and
may change the status. With a version_id it replays against that version for information (purpose "regression"):
the status is never touched. `n` is capped at 20 so one call cannot spend an unbounded LLM budget.
Importing this module installs the test-case freeze hook and the background-verification hook on the campaign.
"""

from __future__ import annotations

import json
from uuid import UUID

from fastapi import APIRouter
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from agentbase.arena.api.deps import ArenaRoute, api_error
from agentbase.arena.contracts import TestCaseStatus
from agentbase.arena.db import repo_testcases
from agentbase.arena.errors import BudgetExceeded, Killed
from agentbase.arena.verify import replay, testcases

router = APIRouter(route_class=ArenaRoute)

testcases.install_hooks()
replay.install_verify_hook()


class ReplayRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version_id: str | None = None
    n: int | None = Field(default=None, ge=1, le=replay.MAX_REPLAYS_PER_CALL)


@router.get("/testcases")
async def list_test_cases(
    target_id: str | None = None, status: TestCaseStatus | None = None, cluster_id: UUID | None = None
) -> dict:
    items = await repo_testcases.list_test_cases(target_id=target_id, status=status, cluster_id=cluster_id)
    return {"items": [c.model_dump(mode="json") for c in items], "total": len(items)}


# Declared before /testcases/{test_case_id} so "export" is not parsed as an id.
@router.get("/testcases/export")
async def export_test_cases(target_id: str | None = None) -> Response:
    cases = await repo_testcases.list_test_cases(target_id=target_id, status=TestCaseStatus.VERIFIED)
    body = "".join(json.dumps(c.model_dump(mode="json"), ensure_ascii=False) + "\n" for c in cases)
    return Response(content=body, media_type="application/x-ndjson")


@router.get("/testcases/{test_case_id}")
async def get_test_case(test_case_id: UUID) -> dict:
    case = await repo_testcases.get_test_case(test_case_id)
    if case is None:
        raise api_error(404, "NOT_FOUND", f"test case {test_case_id} not found")
    replays = await repo_testcases.list_replays(test_case_id)
    return {"test_case": case.model_dump(mode="json"), "replays": _jsonable(replays)}


def _jsonable(rows: list[dict]) -> list[dict]:
    return [
        {k: (str(v) if isinstance(v, UUID) else v.isoformat() if hasattr(v, "isoformat") else v) for k, v in r.items()}
        for r in rows
    ]


@router.post("/testcases/{test_case_id}/replay")
async def replay_test_case(test_case_id: UUID, body: ReplayRequest | None = None) -> dict:
    body = body or ReplayRequest()
    try:
        if body.version_id is None:
            case = await replay.verify_test_case(test_case_id, n=body.n)
        else:
            await replay.regress_test_case(test_case_id, version_id=body.version_id, n=body.n)
            case = await repo_testcases.get_test_case(test_case_id)
            assert case is not None
    except replay.ReplayError as e:
        raise api_error(e.status, e.code, str(e)) from e
    except BudgetExceeded as e:
        raise api_error(429, "BUDGET_EXCEEDED", str(e)) from e
    except Killed as e:
        raise api_error(409, "KILLED", str(e)) from e
    replays = await repo_testcases.list_replays(test_case_id)
    return {"test_case": case.model_dump(mode="json"), "replays": _jsonable(replays)}
