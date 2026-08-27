import functools
from collections.abc import Callable
from typing import Any

from langchain_core.tools import BaseTool, tool

call_trace: list[dict[str, Any]] = []


def register_tool(func: Callable) -> BaseTool:
    """Wrap a function as a LangChain tool and log every invocation to `call_trace`."""

    @functools.wraps(func)
    def wrapped(*args, **kwargs):
        result = func(*args, **kwargs)
        call_trace.append({"tool": func.__name__, "args": args, "kwargs": kwargs, "result": result})
        return result

    return tool(wrapped)


def clear_trace() -> None:
    call_trace.clear()
