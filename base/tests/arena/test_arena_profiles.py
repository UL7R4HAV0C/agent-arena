"""Lean and full profiles: suite sizes, default suite selection, first-look judge k."""

import pytest
import yaml

from agentbase.arena.config import get_arena_settings
from agentbase.arena.data import datasets
from agentbase.arena.eval import suite as su
from agentbase.arena.eval.simulator import SimulatedBorrowerSource, scenario_variables


@pytest.fixture(autouse=True)
def _fresh_settings():
    get_arena_settings.cache_clear()
    yield
    get_arena_settings.cache_clear()


def test_lean_suite_sizes():
    lean = su.load_suite("lean")
    assert (lean.golden, lean.simulated, lean.batch, lean.max_looks, lean.max_borrower_turns, lean.max_saved_cases) == (
        110, 10, 40, 2, 5, 8,
    )
    pool = su.build_pool(lean, 7)
    assert sum(i.item_kind == "golden" for i in pool) == 110
    assert sum(i.item_kind == "simulated" for i in pool) == 10
    aa = su.load_suite("aa")
    assert (aa.golden, aa.simulated, aa.max_looks) == (40, 0, 1)
    assert len(su.build_pool(aa, 7)) == 40
    # suites without the new keys keep falling back to the global settings
    small = su.load_suite("small")
    assert (small.batch, small.max_looks, small.max_borrower_turns) == (None, None, None)


def test_suite_rejects_bad_optional_values(tmp_path, monkeypatch):
    bad = {"suites": {"b": {"golden": 1, "simulated": 0, "max_saved_cases": 0, "max_looks": 0}}}
    (tmp_path / "suites.yaml").write_text(yaml.safe_dump(bad))
    monkeypatch.setenv("ARENA_CONFIG_DIR", str(tmp_path))
    get_arena_settings.cache_clear()
    with pytest.raises(su.SuiteError, match="suite 'b' max_looks"):
        su.load_suite("b")


@pytest.mark.parametrize("profile,suite", [("lean", "lean"), ("full", "full"), ("", "small")])
def test_profile_selects_default_suite(monkeypatch, profile, suite):
    monkeypatch.setenv("ARENA_PROFILE", profile)
    monkeypatch.delenv("JUDGE_ENSEMBLE_K_EVAL", raising=False)
    get_arena_settings.cache_clear()
    s = get_arena_settings()
    assert su.default_suite_id() == suite == s.default_suite
    assert s.judge_ensemble_k_eval == 3
    monkeypatch.setenv("ARENA_PROFILE", "bogus")
    get_arena_settings.cache_clear()
    with pytest.raises(Exception):
        get_arena_settings()


def test_first_look_k_override(monkeypatch):
    s = get_arena_settings()
    assert [s.eval_k_for_look(3, n) for n in (0, 1, 2)] == [3, 3, 3]  # switch off by default
    monkeypatch.setenv("ARENA_JUDGE_K_FIRST_LOOK", "1")
    get_arena_settings.cache_clear()
    s = get_arena_settings()
    assert [s.eval_k_for_look(3, n) for n in (0, 1, 2)] == [1, 3, 3]
    assert s.eval_k_for_look(1, 0) == 1  # never raises k above the run's own k


def test_turn_cap_comes_from_suite():
    item = next(i for i in su.build_pool(su.load_suite("lean"), 7) if i.item_kind == "simulated")
    acct = next(a for a in datasets.load_accounts() if a["account_id"] == item.account_id)
    variables = scenario_variables(acct)
    cap = su.load_suite("lean").max_borrower_turns
    assert cap == 5 and get_arena_settings().arena_max_turns == 10
    src = su.borrower_source_for(item, variables, 1, "scope", cap)
    assert isinstance(src, SimulatedBorrowerSource) and src.max_turns == 5
    assert su.borrower_source_for(item, variables, 1, "scope").max_turns == 10
