from pathlib import Path

import pytest

from agentbase.demo.toy_graph import run_toy_demo
from agentbase.eval.runner import print_report, run_eval

TOY_CRITERIA_PATH = str(
    Path(__file__).resolve().parents[1] / "src" / "agentbase" / "demo" / "toy_criteria.yaml"
)


@pytest.mark.integration
def test_toy_demo_end_to_end():
    results = run_toy_demo()

    outcomes = run_eval(results, TOY_CRITERIA_PATH)

    assert print_report(outcomes) is True
