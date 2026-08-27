import operator
from typing import Annotated, TypedDict


class AgentState(TypedDict, total=False):
    input: str
    worker_outputs: Annotated[list[dict], operator.add]
    result: dict
