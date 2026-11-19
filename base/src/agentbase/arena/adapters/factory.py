"""Adapter registry. "http_chat" is built in; "template_http" and "voice" register themselves on import
(imported lazily by name, so this module works before they exist)."""

from __future__ import annotations

import importlib
from collections.abc import Callable

from agentbase.arena.adapters.base import ChannelAdapter
from agentbase.arena.adapters.http_chat import HttpChatAdapter
from agentbase.arena.contracts import TargetSpec
from agentbase.arena.errors import ArenaError

AdapterFactory = Callable[[TargetSpec], ChannelAdapter]

_LAZY_MODULES = {
    "template_http": "agentbase.arena.adapters.template_http",
    "voice": "agentbase.arena.adapters.voice",
}


class UnknownAdapter(ArenaError):
    """target.adapter names no registered adapter."""


_REGISTRY: dict[str, AdapterFactory] = {"http_chat": lambda target: HttpChatAdapter()}


def register_adapter(name: str, factory: AdapterFactory) -> None:
    _REGISTRY[name] = factory


def make_adapter(target: TargetSpec) -> ChannelAdapter:
    name = target.adapter
    if name not in _REGISTRY and name in _LAZY_MODULES:
        try:
            importlib.import_module(_LAZY_MODULES[name])
        except ModuleNotFoundError as e:
            if e.name != _LAZY_MODULES[name]:
                raise
    factory = _REGISTRY.get(name)
    if factory is None:
        raise UnknownAdapter(f"target {target.id!r} uses unknown adapter {name!r}; registered: {sorted(_REGISTRY)}")
    return factory(target)
