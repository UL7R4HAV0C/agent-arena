"""Small example tools registered against the toy demo — replace on hackathon day."""

import ast

from agentbase.tools.registry import register_tool

_ALLOWED_NODES = (
    ast.Expression,
    ast.BinOp,
    ast.UnaryOp,
    ast.Constant,
    ast.Add,
    ast.Sub,
    ast.Mult,
    ast.Div,
    ast.USub,
)


def _validate_calculator_ast(tree: ast.AST) -> None:
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED_NODES):
            raise ValueError(f"Expression contains a disallowed construct: {type(node).__name__}")
        if isinstance(node, ast.Constant) and not isinstance(node.value, int | float):
            raise ValueError("Expression contains a disallowed constant type.")


@register_tool
def calculator(expression: str) -> str:
    """Evaluate a simple arithmetic expression, e.g. '2 + 3 * 4'. Only + - * / and parens/numbers."""
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError as exc:
        raise ValueError(f"Invalid expression: {exc}") from exc

    _validate_calculator_ast(tree)

    try:
        return str(eval(compile(tree, "<calc>", "eval"), {"__builtins__": {}}, {}))
    except ZeroDivisionError as exc:
        raise ValueError("Division by zero") from exc


@register_tool
def lookup_stub(term: str) -> str:
    """Stub lookup tool — replace with a real API/DB call per-problem on hackathon day."""
    return f"No real lookup wired up yet for '{term}' — replace this tool with a real one."
