"""Calibration routes: the latest holdout report and a way to run a split."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from agentbase.arena.api.deps import ArenaRoute, api_error
from agentbase.arena.judge import calibration
from agentbase.arena.judge.calibration import CalibrationReport

router = APIRouter(prefix="/calibration", route_class=ArenaRoute)


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    split: Literal["tune", "calibrate", "holdout"]
    force: bool = False


@router.get("")
async def latest() -> CalibrationReport:
    report = await calibration.latest_holdout_report()
    if report is None:
        raise api_error(404, "NOT_FOUND", "no holdout calibration run exists yet")
    return report


@router.post("/run")
async def run(body: RunRequest) -> CalibrationReport:
    try:
        return await calibration.evaluate_split(body.split, force=body.force)
    except calibration.HoldoutAlreadyUsed as exc:
        raise api_error(409, "HOLDOUT_ALREADY_USED", str(exc)) from exc
    except calibration.CalibrationError as exc:
        raise api_error(422, "CALIBRATION_ERROR", str(exc)) from exc
