from agentbase.eval.checks import check_threshold
from agentbase.eval.runner import print_report, run_eval


def test_run_eval_mixed_pass_fail(tmp_path):
    criteria_file = tmp_path / "criteria.yaml"
    criteria_file.write_text(
        """
- name: accuracy_ok
  type: threshold
  path: metrics.accuracy
  min: 0.7
- name: has_summary_fields
  type: required_fields
  path: result
  fields: [summary, confidence]
- name: dialects_covered
  type: set_coverage
  path: dialects
  min_count: 6
"""
    )

    results = {
        "metrics": {"accuracy": 0.82},
        "result": {"summary": "ok"},
        "dialects": ["a", "b", "c"],
    }

    outcomes = run_eval(results, str(criteria_file))

    assert outcomes[0].passed is True
    assert outcomes[1].passed is False
    assert outcomes[2].passed is False
    assert print_report(outcomes) is False


def test_check_with_missing_path_fails_gracefully(tmp_path):
    """A bad `path` in a criterion must fail just that one check, not crash the
    whole eval run with a KeyError/TypeError (this is what let the toy demo's
    output-shape bug go undetected)."""
    criteria_file = tmp_path / "criteria.yaml"
    criteria_file.write_text(
        """
- name: missing_path
  type: required_fields
  path: does.not.exist
  fields: [summary]
"""
    )

    outcomes = run_eval({"result": {"summary": "ok"}}, str(criteria_file))

    assert outcomes[0].passed is False
    assert "not found" in outcomes[0].detail


def test_check_threshold_max_branch():
    # Only the `min` branch was previously exercised anywhere; cover `max` too.
    passing = check_threshold({"latency_ms": 50}, "latency_ok", "latency_ms", max=100)
    failing = check_threshold({"latency_ms": 150}, "latency_ok", "latency_ms", max=100)

    assert passing.passed is True
    assert failing.passed is False
