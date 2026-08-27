from pathlib import Path

import yaml

from agentbase.eval.checks import CHECKS, CheckResult


def load_criteria(path: str) -> list[dict]:
    return yaml.safe_load(Path(path).read_text())


def run_eval(results: dict, criteria_path: str) -> list[CheckResult]:
    criteria = load_criteria(criteria_path)
    outcomes = []
    for c in criteria:
        check_fn = CHECKS[c["type"]]
        kwargs = {k: v for k, v in c.items() if k != "type"}
        outcomes.append(check_fn(results, **kwargs))
    return outcomes


def print_report(outcomes: list[CheckResult]) -> bool:
    all_passed = True
    for o in outcomes:
        status = "PASS" if o.passed else "FAIL"
        print(f"[{status}] {o.name}: {o.detail}")
        all_passed = all_passed and o.passed
    return all_passed
