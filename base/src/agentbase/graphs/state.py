"""Shared LangGraph state shape used by both the pipeline and supervisor graph templates."""

import operator
from typing import Annotated, TypedDict


class AgentState(TypedDict, total=False):
    input: str
    worker_outputs: Annotated[list[dict], operator.add]
    result: dict
