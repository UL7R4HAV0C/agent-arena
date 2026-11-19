from uuid import uuid4

import numpy as np
import pytest

from agentbase.arena import config as arena_config
from agentbase.arena.errors import ArenaError
from agentbase.arena.eval import segments
from agentbase.arena.eval.segments import benjamini_hochberg, holm, segment_results, undecided_segments
from agentbase.arena.eval.stats import PairedItem


@pytest.fixture(autouse=True)
def _fast_settings(monkeypatch):
    s = arena_config.get_arena_settings().model_copy(update={"bootstrap_b": 300, "permutation_n": 1000})
    monkeypatch.setattr(segments, "get_arena_settings", lambda: s)


def _it(i, lang, bp, cp, bucket="B1", persona="p1"):
    return PairedItem(item_id=f"{lang}{i}", language=lang, bucket=bucket, persona_id=persona,
                      baseline_passed=bp, candidate_passed=cp)  # fmt: skip


def test_holm_and_bh_match_reference_values():
    p = [0.01, 0.04, 0.03, 0.005]
    assert holm(p) == pytest.approx([0.03, 0.06, 0.06, 0.02])
    assert benjamini_hochberg(p) == pytest.approx([0.02, 0.04, 0.04, 0.02])
    assert holm([0.6, 0.9]) == pytest.approx([1.0, 1.0])  # capped at 1
    assert holm([]) == [] and benjamini_hochberg([]) == []
    with pytest.raises(ArenaError):
        holm([1.5])


def _planted(n=30):
    items = []
    for i in range(n):  # hi: baseline passes all, candidate fails 9 of 30 (0.30 drop)
        items.append(_it(i, "hi", True, i >= 9))
    for i in range(n):
        items.append(_it(i, "en", True, True))
    return items


def test_planted_regression_in_one_language_is_flagged():
    res = segment_results(_planted(), uuid4(), seed=1)
    flagged = {(r.dimension, r.value) for r in res if r.flagged_regression}
    assert ("language", "hi") in flagged
    assert ("language", "en") not in flagged
    hi = next(r for r in res if (r.dimension, r.value) == ("language", "hi"))
    assert hi.delta == pytest.approx(-0.30) and hi.min_effect_met and hi.p_holm < 0.05 and hi.p_bh <= hi.p_holm


def test_noise_only_data_flags_nothing_in_200_seeds_at_most_5_percent():
    langs = ["en", "hi", "ta"]
    hits = 0
    for seed in range(200):
        rng = np.random.default_rng(10_000 + seed)
        items = []
        for k in range(60):
            lang = langs[k % 3]
            b = bool(rng.random() < 0.6)
            c = bool(rng.random() < 0.6)
            items.append(_it(k, lang, b, c, bucket=f"B{k % 2}", persona=f"p{k % 2}"))
        res = segment_results(items, uuid4(), seed=seed)
        hits += any(r.flagged_regression for r in res)
    assert hits <= 10


def test_small_segment_never_flagged_and_listed_undecided():
    items = _planted() + [_it(i, "ta", True, False) for i in range(5)]
    res = segment_results(items, uuid4(), seed=3)
    ta = next(r for r in res if (r.dimension, r.value) == ("language", "ta"))
    assert ta.delta == -1.0 and ta.n_pairs == 5
    assert not ta.flagged_regression and ta.p_holm == 1.0 and ta.p_bh == 1.0
    assert ("language", "ta") in undecided_segments(res)
    assert ("language", "hi") not in undecided_segments(res)  # flagged, so decided


def test_large_delta_without_significance_not_flagged():
    # 20 pairs, 4 regress, 0 improve: delta -0.2 <= -0.10, but a very large family inflates Holm.
    items = [_it(i, "hi", True, i >= 4) for i in range(20)]
    # Many tiny-but-testable noisy segments enlarge the family via buckets.
    for b in range(40):
        items += [_it(f"{b}_{j}", "en", j % 2 == 0, j % 2 == 0, bucket=f"X{b}") for j in range(20)]
    res = segment_results(items, uuid4(), seed=5)
    hi = next(r for r in res if (r.dimension, r.value) == ("language", "hi"))
    assert hi.min_effect_met and hi.p_raw < 0.2 and hi.p_holm >= 0.05
    assert not hi.flagged_regression
    assert ("language", "hi") in undecided_segments(res)  # not flagged and CI reaches below -delta


def test_results_deterministic_for_seed():
    eid = uuid4()
    a = segment_results(_planted(), eid, seed=7)
    b = segment_results(_planted(), eid, seed=7)
    assert a == b
    c = segment_results(_planted(), eid, seed=8)
    assert [r.ci_low for r in a] != [r.ci_low for r in c]


def test_exhausted_small_segment_is_not_undecided():
    items = _planted() + [_it(i, "ta", True, False) for i in range(5)]
    res = segment_results(items, uuid4(), seed=3)
    assert ("language", "ta") in undecided_segments(res, {("language", "ta"): 3})  # pool has more to sample
    assert ("language", "ta") not in undecided_segments(res, {("language", "ta"): 0})  # pool exhausted
    assert ("language", "ta") not in undecided_segments(res, {})
