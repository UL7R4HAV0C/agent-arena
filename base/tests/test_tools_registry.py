import pytest

from agentbase.tools.examples import calculator, lookup_stub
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
    with pytest.raises(ValueError, match="disallowed construct"):
        calculator.invoke({"expression": "__import__('os')"})


def test_calculator_rejects_power_operator_dos():
    # ** (ast.Pow) is deliberately excluded from the allowlist: something like
    # 9**9**9 would produce a ~370-million-digit integer, a CPU/memory DoS
    # reachable from LLM-generated input.
    clear_trace()

    with pytest.raises(ValueError, match="disallowed construct"):
        calculator.invoke({"expression": "9**9**9"})


def test_calculator_division_by_zero_raises_clean_value_error():
    clear_trace()

    with pytest.raises(ValueError, match="Division by zero"):
        calculator.invoke({"expression": "1/0"})


def test_lookup_stub_returns_placeholder_and_traces():
    clear_trace()

    result = lookup_stub.invoke({"term": "grace period"})

    assert "grace period" in result
    assert call_trace[-1]["tool"] == "lookup_stub"


def test_register_tool_records_error_in_trace_before_reraising():
    clear_trace()

    with pytest.raises(ValueError):
        calculator.invoke({"expression": "1/0"})

    assert call_trace[-1]["tool"] == "calculator"
    assert "error" in call_trace[-1]
    assert "ValueError" in call_trace[-1]["error"]
