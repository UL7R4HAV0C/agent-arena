from typing import Any

from pydantic import BaseModel


class CheckResult(BaseModel):
    name: str
    passed: bool
    detail: str


class _PathNotFound:
    """Sentinel returned by `_get_path` when the path can't be resolved."""


_PATH_NOT_FOUND = _PathNotFound()


def _get_path(data: dict, path: str) -> Any:
    """Traverse a dotted path into `data`. Returns the `_PATH_NOT_FOUND` sentinel
    (rather than raising) if any segment is missing or not indexable, so a bad
    path fails just the one check instead of aborting the whole eval run."""
    value: Any = data
    try:
        for part in path.split("."):
            value = value[part]
    except (KeyError, TypeError, IndexError):
        return _PATH_NOT_FOUND
    return value


# `min`/`max` param names intentionally shadow the builtins to match the YAML
# criteria keys 1:1 with run_eval's `**kwargs`-style dispatch (kwargs = {k: v
# for k, v in c.items() if k != "type"}) — renaming them here would require a
# separate kwarg-renaming layer in runner.py for no real benefit.
def check_threshold(
    data: dict, name: str, path: str, min: float | None = None, max: float | None = None
) -> CheckResult:
    value = _get_path(data, path)
    if value is _PATH_NOT_FOUND:
        return CheckResult(name=name, passed=False, detail=f"path '{path}' not found in results")
    ok = True
    if min is not None and value < min:
        ok = False
    if max is not None and value > max:
        ok = False
    return CheckResult(name=name, passed=ok, detail=f"{path}={value} (min={min}, max={max})")


def check_required_fields(data: dict, name: str, path: str, fields: list[str]) -> CheckResult:
    value = _get_path(data, path)
    if value is _PATH_NOT_FOUND:
        return CheckResult(name=name, passed=False, detail=f"path '{path}' not found in results")
    missing = [f for f in fields if f not in value]
    return CheckResult(name=name, passed=not missing, detail=f"missing={missing}" if missing else "all present")


def check_set_coverage(data: dict, name: str, path: str, min_count: int) -> CheckResult:
    value = _get_path(data, path)
    if value is _PATH_NOT_FOUND:
        return CheckResult(name=name, passed=False, detail=f"path '{path}' not found in results")
    count = len(set(value))
    return CheckResult(name=name, passed=count >= min_count, detail=f"covered={count} (min={min_count})")


CHECKS = {
    "threshold": check_threshold,
    "required_fields": check_required_fields,
    "set_coverage": check_set_coverage,
}
