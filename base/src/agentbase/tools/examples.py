from agentbase.tools.registry import register_tool


@register_tool
def calculator(expression: str) -> str:
    """Evaluate a simple arithmetic expression, e.g. '2 + 3 * 4'. Digits and + - * / ( ) . only."""
    allowed = set("0123456789+-*/(). ")
    if not set(expression) <= allowed:
        raise ValueError("Expression contains disallowed characters.")
    return str(eval(expression, {"__builtins__": {}}, {}))  # noqa: S307 — input is character-allowlisted above


@register_tool
def lookup_stub(term: str) -> str:
    """Stub lookup tool — replace with a real API/DB call per-problem on hackathon day."""
    return f"No real lookup wired up yet for '{term}' — replace this tool with a real one."
