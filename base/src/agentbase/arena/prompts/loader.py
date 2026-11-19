"""Hot-reloading Jinja prompt loader with source hashes."""

from __future__ import annotations

import hashlib
import threading
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from jinja2 import Environment, StrictUndefined
from pydantic import BaseModel

from agentbase.arena.config import get_arena_settings
from agentbase.arena.errors import PromptPathError


class RenderedPrompt(BaseModel):
    name: str
    text: str
    source_hash: str  # "sha256:<hex>" of the template source


class PromptLoader:
    def __init__(self, root: Path | None = None) -> None:
        self.root = Path(root if root is not None else get_arena_settings().arena_prompts_dir).resolve()
        self._env = Environment(undefined=StrictUndefined, autoescape=False, keep_trailing_newline=True)
        # path -> (mtime_ns, source, hash, compiled template or None)
        self._cache: dict[Path, tuple[int, str, str, Any]] = {}
        self._lock = threading.Lock()

    def _resolve(self, name: str) -> Path:
        path = (self.root / name).resolve()
        if not path.is_relative_to(self.root) or path == self.root:
            raise PromptPathError(f"prompt name escapes prompts root: {name!r}")
        if not path.is_file():
            raise PromptPathError(f"prompt not found: {name!r}")
        return path

    def _entry(self, name: str) -> tuple[int, str, str, Any]:
        path = self._resolve(name)
        mtime = path.stat().st_mtime_ns
        with self._lock:
            hit = self._cache.get(path)
            if hit is not None and hit[0] == mtime:
                return hit
            source = path.read_text(encoding="utf-8")
            digest = "sha256:" + hashlib.sha256(source.encode("utf-8")).hexdigest()
            entry = (mtime, source, digest, None)
            self._cache[path] = entry
            return entry

    def render(self, name: str, **variables: Any) -> RenderedPrompt:
        mtime, source, digest, template = self._entry(name)
        if template is None:
            template = self._env.from_string(source)
            with self._lock:
                self._cache[self._resolve(name)] = (mtime, source, digest, template)
        return RenderedPrompt(name=name, text=template.render(**variables), source_hash=digest)

    def render_plain(self, name: str) -> str:
        """The raw source text of a prompt file (no Jinja); the caller substitutes its own placeholders."""
        return self._entry(name)[1]

    def load_yaml(self, name: str) -> dict:
        data = yaml.safe_load(self._entry(name)[1])
        return data if data is not None else {}

    def source_hash(self, name: str) -> str:
        return self._entry(name)[2]


@lru_cache
def get_prompt_loader() -> PromptLoader:
    return PromptLoader()
