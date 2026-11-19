import numpy as np
import pytest

from agentbase.arena.errors import ArenaError
from agentbase.arena.eval.stats import PairedItem, compare, decide, paired_bootstrap, paired_permutation_p


def _item(i, bp, cp, bq=None, cq=None):
    return PairedItem(
        item_id=f"i{i}", language="en", bucket="B1", persona_id="p",
        baseline_passed=bp, candidate_passed=cp, baseline_quality=bq, candidate_quality=cq,
    )  # fmt: skip


def test_bootstrap_seeded_and_ci_contains_mean():
    diffs = np.array([1, 0, 1, 1, 0, -1, 1, 0, 1, 1, 0, 1], dtype=float)
    a = paired_bootstrap(diffs, b=1000, level=0.95, seed=7)
    assert a == paired_bootstrap(diffs, b=1000, level=0.95, seed=7)
    assert a != paired_bootstrap(diffs, b=1000, level=0.95, seed=8)
    mean, lo, hi = a
    assert mean == pytest.approx(diffs.mean())
    assert lo <= mean <= hi
    # wider level gives a wider interval
    _, lo99, hi99 = paired_bootstrap(diffs, b=1000, level=0.99, seed=7)
    assert (hi99 - lo99) >= (hi - lo)
    with pytest.raises(ArenaError):
        paired_bootstrap(np.array([]), b=10, level=0.95, seed=1)


# (delta, ci_low, ci_high, n_pairs, expected); min_effect=0.05, margin=0.05
_TABLE = [
    (0.10, 0.04, 0.16, 50, "improved"),
    (0.05, 0.001, 0.09, 50, "improved"),  # delta exactly at min_effect
    (0.10, 0.0, 0.2, 50, "inconclusive"),  # ci_low == 0 is not > 0, and CI outside margin
    (0.04, 0.01, 0.07, 50, "inconclusive"),  # significant but below min_effect, CI exceeds margin
    (-0.10, -0.16, -0.04, 50, "regressed"),
    (-0.05, -0.09, -0.001, 50, "regressed"),
    (-0.04, -0.07, -0.01, 50, "inconclusive"),
    (0.01, -0.03, 0.04, 50, "equivalent"),
    (0.0, -0.05, 0.05, 50, "equivalent"),  # CI exactly on the margin
    (0.0, -0.06, 0.04, 50, "inconclusive"),
    (0.20, 0.10, 0.30, 1, "inconclusive"),  # fewer than 2 pairs wins over everything
    (0.0, 0.0, 0.0, 0, "inconclusive"),
]


@pytest.mark.parametrize(("delta", "lo", "hi", "n", "expected"), _TABLE)
def test_decide_improved_regressed_equivalent_inconclusive_table(delta, lo, hi, n, expected):
    assert decide(delta, lo, hi, min_effect=0.05, margin=0.05, n_pairs=n) == expected


def test_significant_but_below_min_effect_inside_margin_is_equivalent():
    assert decide(0.03, 0.01, 0.04, min_effect=0.05, margin=0.05, n_pairs=500) == "equivalent"
    # end to end: 30 of 1000 items improve, so delta 0.03 with a tight positive CI
    items = [_item(i, False, i < 30) for i in range(1000)]
    r = compare("pass_rate", items, seed=3)
    assert r.ci_low > 0
    assert r.delta == pytest.approx(0.03)
    assert r.verdict == "equivalent"


def test_all_zero_diffs_equivalent():
    items = [_item(i, i % 2 == 0, i % 2 == 0) for i in range(20)]
    r = compare("pass_rate", items, seed=1)
    assert (r.delta, r.ci_low, r.ci_high, r.p_value) == (0.0, 0.0, 0.0, 1.0)
    assert r.verdict == "equivalent"
    assert paired_permutation_p(np.zeros(10), n=100, seed=1) == 1.0


def test_compare_detects_improvement_and_regression():
    up = compare("pass_rate", [_item(i, i < 20, i < 80) for i in range(100)], seed=1)
    assert up.verdict == "improved"
    assert up.baseline == pytest.approx(0.2) and up.candidate == pytest.approx(0.8)
    assert up.p_value < 0.01 and up.n_pairs == 100
    down = compare("pass_rate", [_item(i, i < 80, i < 20) for i in range(100)], seed=1)
    assert down.verdict == "regressed" and down.delta == pytest.approx(-0.6)
    assert compare("pass_rate", [], seed=1).verdict == "inconclusive"
    assert compare("pass_rate", [_item(0, False, True)], seed=1).verdict == "inconclusive"


def test_permutation_p_uniform_under_null_simulation():
    rng = np.random.default_rng(123)
    ps = np.array([paired_permutation_p(rng.choice([-1.0, 1.0], size=25), n=199, seed=int(s)) for s in range(400)])
    # valid test: P(p <= alpha) must not exceed alpha by much; discrete data makes it conservative
    assert (ps <= 0.05).mean() <= 0.09
    assert (ps <= 0.5).mean() <= 0.56
    assert (ps <= 0.5).mean() >= 0.35
    # strong signal gives a tiny p, and the (count+1)/(n+1) floor holds
    p = paired_permutation_p(np.ones(30), n=199, seed=1)
    assert p == pytest.approx(1 / 200)


def test_quality_scaled_to_unit_interval():
    items = [_item(0, True, True, 1, 5), _item(1, True, True, 3, 3), _item(2, True, True, 5, 5)]
    items.append(_item(3, True, True, None, 5))  # dropped: only one quality present
    items.append(_item(4, True, True, 2, None))  # dropped
    r = compare("quality_mean", items, seed=1)
    assert r.n_pairs == 3
    assert r.baseline == pytest.approx((0.0 + 0.5 + 1.0) / 3)
    assert r.candidate == pytest.approx((1.0 + 0.5 + 1.0) / 3)
    assert r.delta == pytest.approx(1 / 3)
    assert 0.0 <= r.ci_low <= r.ci_high <= 1.0
