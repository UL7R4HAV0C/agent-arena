import pytest

from agentbase.tools.examples import calculator
from agentbase.tools.registry import call_trace, clear_trace


def test_calculator_evaluates_expression():
    clear_trace()

    result = calculator.invoke({"expression": "2 + 3 * 4"})

    assert result == "14"
    assert call_trace[-1]["tool"] == "calculator"


def test_calculator_rejects_disallowed_characters():
    clear_trace()

    # Observed behavior with the installed langchain-core (1.6.0): StructuredTool.invoke()
    # re-raises the underlying function's ValueError rather than returning an error string.
    with pytest.raises(ValueError, match="disallowed characters"):
        calculator.invoke({"expression": "__import__('os')"})
