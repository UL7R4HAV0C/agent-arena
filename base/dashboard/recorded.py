"""Recorded replay store for the dashboard. Plain JSON on disk, no streamlit and no arena imports.

Layout: <recordings_dir>/<name>/manifest.json plus one <key>.json per captured GET, where
key = sha256 of the normalised path and the sorted, stringified params. Written by `record-demo`.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl

DEFAULT_DIR = "/app/data/recordings"
MANIFEST = "manifest.json"
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")


def normalise(path: str, params: dict | None = None) -> tuple[str, dict[str, str]]:
    """Canonical (path, params): leading slash, query string folded into params, empty and None params dropped."""
    raw_path, _, query = str(path).partition("?")
    merged: dict[str, Any] = dict(parse_qsl(query, keep_blank_values=False))
    merged.update(params or {})
    clean = {str(k): str(v) for k, v in merged.items() if v is not None and v != ""}
    return "/" + raw_path.strip().lstrip("/"), clean


def request_key(path: str, params: dict | None = None) -> str:
    p, clean = normalise(path, params)
    material = json.dumps([p, sorted(clean.items())], ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(material.encode()).hexdigest()


def is_sealed_path(path: str) -> bool:
    """True for any path that points into the sealed area; nothing under it may be recorded."""
    p, _ = normalise(path)
    return any(seg.lower() == "sealed" for seg in p.split("/"))


def recordings_root() -> Path:
    return Path(os.environ.get("ARENA_RECORDINGS_DIR") or DEFAULT_DIR)


def _read_manifest(directory: Path) -> dict | None:
    try:
        data = json.loads((directory / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def list_recordings(root: Path | None = None) -> list[Path]:
    """Recording directories that have a manifest, oldest first (by recorded_at, then mtime, then name)."""
    base = root or recordings_root()
    if not base.is_dir():
        return []
    found = []
    for d in base.iterdir():
        manifest = _read_manifest(d) if d.is_dir() and not d.name.startswith(".") else None
        if manifest is not None:
            found.append((str(manifest.get("recorded_at") or ""), d.stat().st_mtime, d.name, d))
    return [t[3] for t in sorted(found)]


def resolve_recording(name: str | None = None, root: Path | None = None) -> Path | None:
    """The named recording, or the newest one when name is empty. None when there is none."""
    base = root or recordings_root()
    name = name or os.environ.get("ARENA_RECORDING") or None
    if name:
        if not NAME_RE.fullmatch(name):
            return None
        d = base / name
        return d if _read_manifest(d) is not None else None
    found = list_recordings(base)
    return found[-1] if found else None


class RecordedStore:
    def __init__(self, dir: Path) -> None:  # noqa: A002 - name fixed by the plan's interface
        self.dir = Path(dir)

    def get(self, path: str, params: dict | None = None) -> Any | None:
        """The recorded payload for this GET, or None when it was not recorded."""
        try:
            doc = json.loads((self.dir / f"{request_key(path, params)}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return doc.get("payload") if isinstance(doc, dict) else None

    def manifest(self) -> dict:
        return _read_manifest(self.dir) or {}
