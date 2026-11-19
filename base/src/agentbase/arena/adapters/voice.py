"""VoiceAdapter: placeholder for the voice channel (stretch goal). Every method raises NotImplementedError."""

from __future__ import annotations

from agentbase.arena.adapters.base import AdapterContext, AgentReply
from agentbase.arena.adapters.factory import register_adapter
from agentbase.arena.contracts import TargetSpec

_MSG = "voice adapter is a stretch goal"


class VoiceAdapter:
    async def open(self, ctx: AdapterContext) -> None:
        raise NotImplementedError(_MSG)

    async def send(self, text: str) -> AgentReply:
        raise NotImplementedError(_MSG)

    async def close(self) -> None:
        raise NotImplementedError(_MSG)


def _make(target: TargetSpec) -> VoiceAdapter:
    return VoiceAdapter()


register_adapter("voice", _make)
