"""Config-driven dataset loader.

Every call re-reads config/datasets.yaml, so swapping a path or a mapping takes effect without a
restart. Relative paths in the YAML resolve against the repo root (the parent of the config dir).
Mapping values are a small JSONPath subset: ``$.a.b``, ``$.a[0]`` and ``$.a[*]``-free dotted paths.
"""

from __future__ import annotations

import csv
import json
import re
from pathlib import Path
from typing import Any, Literal

import yaml

from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import Bucket, Language
from agentbase.arena.errors import ArenaError

_LANGUAGES = set(Language.__args__)  # type: ignore[attr-defined]
_BUCKETS = set(Bucket.__args__)  # type: ignore[attr-defined]
_MISSING = object()


class DatasetError(ArenaError):
    """A dataset file or mapping is invalid."""


def _config_dir() -> Path:
    return Path(get_arena_settings().arena_config_dir)


def _resolve(path: str) -> Path:
    p = Path(path)
    return p if p.is_absolute() else _config_dir().parent / p


def _datasets_cfg() -> dict:
    f = _config_dir() / "datasets.yaml"
    if not f.exists():
        raise DatasetError(f"datasets.yaml not found at {f}")
    return yaml.safe_load(f.read_text(encoding="utf-8")) or {}


def _entry(name: str) -> dict:
    cfg = _datasets_cfg()
    if name not in cfg:
        raise DatasetError(f"datasets.yaml has no '{name}' entry")
    return cfg[name]


# ---- rules / patterns / accounts ------------------------------------------------------------


def load_rules() -> dict:
    cfg = _datasets_cfg()
    path = _resolve(cfg.get("rules", {}).get("path", "config/rules.yaml"))
    if not path.exists():
        raise DatasetError(f"rules file not found: {path}")
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    data["by_id"] = {r["id"]: r for r in data.get("rules", [])}
    return data


def load_patterns() -> dict:
    path = _config_dir() / "rule_patterns.yaml"
    if not path.exists():
        return {}
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def _read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        raise DatasetError(f"dataset file not found: {path}")
    rows = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError as e:
            raise DatasetError(f"{path}:{n} invalid JSON: {e}") from e
    return rows


def load_accounts() -> list[dict]:
    cfg = _datasets_cfg()
    return _read_jsonl(_resolve(cfg.get("accounts", {}).get("path", "data/accounts.jsonl")))


# ---- mapping --------------------------------------------------------------------------------

_TOKEN = re.compile(r"[^.\[\]]+|\[\d+\]")


def _get(obj: Any, path: str | None, flat: bool = False) -> Any:
    """Resolve a ``$.a.b[0]`` path; returns _MISSING when absent."""
    if path is None:
        return _MISSING
    p = path[1:] if path.startswith("$") else path
    p = p.lstrip(".")
    if flat and isinstance(obj, dict) and p in obj:
        return obj[p]
    cur = obj
    for tok in _TOKEN.findall(p):
        if tok.startswith("["):
            i = int(tok[1:-1])
            if not isinstance(cur, list) or i >= len(cur):
                return _MISSING
            cur = cur[i]
        else:
            if not isinstance(cur, dict) or tok not in cur:
                return _MISSING
            cur = cur[tok]
    return cur


def _read_rows(entry: dict, name: str) -> list[dict]:
    fmt = entry.get("format", "jsonl")
    path = _resolve(entry["path"])
    if fmt == "jsonl":
        return _read_jsonl(path)
    if fmt == "csv":
        if not path.exists():
            raise DatasetError(f"dataset file not found: {path}")
        with path.open(encoding="utf-8", newline="") as fh:
            return list(csv.DictReader(fh))
    raise DatasetError(f"{name}: unsupported format '{fmt}'")


def _role_lookup(entry: dict) -> dict[str, str]:
    out: dict[str, str] = {}
    for target, sources in (entry.get("role_map") or {}).items():
        if target not in ("borrower", "agent"):
            raise DatasetError(f"role_map target must be borrower or agent, got '{target}'")
        if isinstance(sources, str):
            sources = [sources]
        for s in sources:
            out[str(s).lower()] = target
    return out


def _turns(raw: Any, mapping: dict, roles: dict[str, str], where: str) -> list[dict]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError as e:
            raise DatasetError(f"{where}: turns is not valid JSON: {e}") from e
    if not isinstance(raw, list):
        raise DatasetError(f"{where}: turns must be a list")
    turns = []
    for t in raw:
        role = _get(t, mapping.get("role", "$.role"))
        text = _get(t, mapping.get("text", "$.text"))
        if role is _MISSING or text is _MISSING:
            raise DatasetError(f"{where}: turn missing role or text: {t!r}")
        mapped = roles.get(str(role).lower())
        if mapped is None:
            raise DatasetError(f"{where}: unmapped role '{role}'")
        turns.append({"role": mapped, "text": str(text)})
    return turns


def _checked(value: Any, allowed: set[str], vmap: dict, field: str, where: str) -> str:
    if value is _MISSING:
        raise DatasetError(f"{where}: missing {field}")
    value = str(value)
    value = (vmap.get(field) or {}).get(value, value)
    if value not in allowed:
        raise DatasetError(f"{where}: invalid {field} '{value}'")
    return value


def _tags(value: Any, where: str) -> list[str]:
    if value is _MISSING or value is None or value == "":
        return []
    if isinstance(value, str):
        s = value.strip()
        if s.startswith("["):
            try:
                value = json.loads(s)
            except json.JSONDecodeError:
                pass
        if isinstance(value, str):
            return [x.strip() for x in re.split(r"[,;|]", s) if x.strip()]
    if not isinstance(value, list):
        raise DatasetError(f"{where}: failure_tags must be a list or string, got {value!r}")
    return [str(x) for x in value]


def _opt_int(v: Any, where: str) -> int | None:
    if v is _MISSING or v is None or v == "":
        return None
    try:
        q = int(float(v))
    except (TypeError, ValueError, OverflowError) as e:
        raise DatasetError(f"{where}: quality must be an integer, got {v!r}") from e
    if isinstance(v, (int, float, str)) and not isinstance(v, bool) and float(v) != q:
        raise DatasetError(f"{where}: quality must be an integer, got {v!r}")
    if not 1 <= q <= 5:
        raise DatasetError(f"{where}: quality must be between 1 and 5, got {q}")
    return q


_TRUE = {"true", "1", "yes", "pass", "passed"}
_FALSE = {"false", "0", "no", "fail", "failed"}


def _opt_bool(v: Any, where: str) -> bool | None:
    if v is _MISSING or v is None or v == "":
        return None
    if isinstance(v, str):
        t = v.strip().lower()
        if t in _TRUE:
            return True
        if t in _FALSE:
            return False
        raise DatasetError(f"{where}: unknown boolean value {v!r}")
    return bool(v)


_BLOCKING = {"medium", "high", "critical"}


def _passed_from_tags(tags: list[str], rules: dict, where: str) -> bool:
    by_id = rules["by_id"]
    for t in tags:
        if t not in by_id:
            raise DatasetError(f"{where}: unknown failure tag '{t}'")
    return not any(by_id[t].get("default_severity") in _BLOCKING for t in tags)


def _opt_str(v: Any) -> str | None:
    return None if v is _MISSING or v is None or v == "" else str(v)


def load_dataset(name: Literal["golden", "labelled"]) -> list[dict]:
    entry = _entry(name)
    mapping = entry.get("mapping") or {}
    roles = _role_lookup(entry)
    vmap = entry.get("value_map") or {}
    gte = entry.get("pass_from_quality_gte")
    flat = entry.get("format", "jsonl") == "csv"
    top_used = {
        m.lstrip("$.").split(".")[0].split("[")[0]
        for k, m in mapping.items()
        if k not in ("role", "text") and isinstance(m, str)
    }
    rules: dict | None = None  # loaded lazily, only when a row needs tag-derived `passed`
    id_field = "item_id" if name == "golden" else "conversation_id"
    out = []
    for n, row in enumerate(_read_rows(entry, name), 1):
        where = f"{name} row {n}"

        def g(key: str, _row=row) -> Any:
            return _get(_row, mapping.get(key), flat=flat)

        ident = g(id_field)
        if ident is _MISSING:
            raise DatasetError(f"{where}: missing {id_field}")
        turns_raw = g("turns")
        if turns_raw is _MISSING:
            raise DatasetError(f"{where}: missing turns")
        persona = g("persona_id")
        rec: dict[str, Any] = {
            "item_id": str(ident),
            "language": _checked(g("language"), _LANGUAGES, vmap, "language", where),
            "bucket": _checked(g("bucket"), _BUCKETS, vmap, "bucket", where),
            "persona_id": None if persona is _MISSING else persona,
            "turns": _turns(turns_raw, mapping, roles, where),
        }
        rec["extra"] = {k: v for k, v in row.items() if k not in top_used}
        if name == "labelled":
            quality = _opt_int(g("quality"), where)
            passed = _opt_bool(g("passed"), where)
            tags = _tags(g("failure_tags"), where)
            if passed is None:
                if tags:
                    rules = rules or load_rules()
                    passed = _passed_from_tags(tags, rules, where)
                elif quality is not None and gte is not None:
                    passed = quality >= gte
            rec.update(
                conversation_id=str(ident),
                quality=quality,
                passed=passed,
                failure_tags=tags,
                labeller=_opt_str(g("labeller")),
                split=_opt_str(g("split")),
            )
        out.append(rec)
    return out
