"""Promotion gate routes: POST /gate decides and stores a GateResult; GET /gate?version= lists stored ones."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from agentbase.arena.api.deps import ArenaRoute, api_error
from agentbase.arena.contracts import GateResult
from agentbase.arena.errors import ArenaError
from agentbase.arena.eval import gate

router = APIRouter(prefix="/gate", route_class=ArenaRoute)


class GateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: str
    baseline_version: str | None = None
    eval_run_id: UUID | None = None


@router.post("")
async def post_gate(body: GateRequest) -> GateResult:
    try:
        return await gate.decide_gate(body.version, body.baseline_version, body.eval_run_id)
    except gate.GateNotFound as exc:
        raise api_error(404, "NOT_FOUND", str(exc)) from exc
    except ArenaError as exc:
        raise api_error(422, "GATE_INVALID", str(exc)) from exc


@router.get("")
async def get_gate(version: str) -> list[GateResult]:
    try:
        return await gate.list_gate_results(version)
    except ArenaError as exc:
        raise api_error(422, "GATE_INVALID", str(exc)) from exc
