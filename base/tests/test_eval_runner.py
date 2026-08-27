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
