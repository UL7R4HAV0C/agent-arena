"""Tool registry: wraps plain functions as LangChain tools and traces every call.

`call_trace` is a single unbounded global list, not thread-safe — fine for local
single-threaded hackathon use, but don't reach for this in a concurrent/multi-worker setup.
"""

import functools
from collections.abc import Callable
from typing import Any

from langchain_core.tools import BaseTool, tool

call_trace: list[dict[str, Any]] = []


def register_tool(func: Callable) -> BaseTool:
    """Wrap a function as a LangChain tool and log every invocation (and any error it
    raises) to `call_trace`."""

    @functools.wraps(func)
    def wrapped(*args, **kwargs):
        try:
            result = func(*args, **kwargs)
        except Exception as exc:
            call_trace.append({"tool": func.__name__, "args": args, "kwargs": kwargs, "error": repr(exc)})
            raise
        call_trace.append({"tool": func.__name__, "args": args, "kwargs": kwargs, "result": result})
        return result

    return tool(wrapped)


def clear_trace() -> None:
    call_trace.clear()
