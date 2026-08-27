from typing import Any

from pydantic import BaseModel


class CheckResult(BaseModel):
    name: str
    passed: bool
    detail: str


def _get_path(data: dict, path: str) -> Any:
    value: Any = data
    for part in path.split("."):
        value = value[part]
    return value


def check_threshold(data: dict, name: str, path: str, min: float | None = None, max: float | None = None) -> CheckResult:
    value = _get_path(data, path)
    ok = True
    if min is not None and value < min:
        ok = False
    if max is not None and value > max:
        ok = False
    return CheckResult(name=name, passed=ok, detail=f"{path}={value} (min={min}, max={max})")


def check_required_fields(data: dict, name: str, path: str, fields: list[str]) -> CheckResult:
    value = _get_path(data, path)
    missing = [f for f in fields if f not in value]
    return CheckResult(name=name, passed=not missing, detail=f"missing={missing}" if missing else "all present")


def check_set_coverage(data: dict, name: str, path: str, min_count: int) -> CheckResult:
    value = _get_path(data, path)
    count = len(set(value))
    return CheckResult(name=name, passed=count >= min_count, detail=f"covered={count} (min={min_count})")


CHECKS = {
    "threshold": check_threshold,
    "required_fields": check_required_fields,
    "set_coverage": check_set_coverage,
}
