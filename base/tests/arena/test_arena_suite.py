"""Suite builder: config, pool, stratified first batch, sources, seeds."""

import collections

import pytest
import yaml

from agentbase.arena.config import get_arena_settings
from agentbase.arena.data import datasets
from agentbase.arena.eval import suite as su
from agentbase.arena.eval.simulator import SimulatedBorrowerSource, scenario_variables
from agentbase.arena.eval.suite import SuiteConfig, SuiteError, SuiteItem
from agentbase.arena.runner.engine import ScriptSource


def _item(i, lang="english", bucket="0-30"):
    return SuiteItem(item_id=f"X-{i:03d}", item_kind="golden", language=lang, bucket=bucket,
                     persona_id="p", account_id="A-1", payload={"turns": ["hi"]})


def test_pool_size_full_and_small():
    full = su.build_pool(su.load_suite("full"), 7)
    assert len(full) == 240
    assert sum(i.item_kind == "golden" for i in full) == 150
    assert sum(i.item_kind == "simulated" for i in full) == 90
    assert len({i.item_id for i in full}) == 240
    small = su.build_pool(su.load_suite("small"), 7)
    assert sum(i.item_kind == "golden" for i in small) == 40
    assert sum(i.item_kind == "simulated" for i in small) == 20
    # golden subset is proportional: 12 cells, 40 items -> every cell has 3 or 4
    cells = collections.Counter((i.language, i.bucket) for i in small if i.item_kind == "golden")
    assert len(cells) == 12 and set(cells.values()) <= {3, 4}


def test_suite_config_values_and_errors(tmp_path, monkeypatch):
    full = su.load_suite("full")
    assert (full.golden, full.simulated, full.max_saved_cases) == ("all", 90, 40)
    with pytest.raises(SuiteError, match="unknown suite 'nope'"):
        su.load_suite("nope")
    bad = {"suites": {"bad": {"golden": -1, "simulated": 1, "max_saved_cases": 0}}}
    (tmp_path / "suites.yaml").write_text(yaml.safe_dump(bad))
    monkeypatch.setenv("ARENA_CONFIG_DIR", str(tmp_path))
    get_arena_settings.cache_clear()
    with pytest.raises(SuiteError, match="suite 'bad' golden"):
        su.load_suite("bad")


def test_pool_identical_for_same_seed():
    s = su.load_suite("small")
    a, b = su.build_pool(s, 11), su.build_pool(s, 11)
    assert [i.model_dump() for i in a] == [i.model_dump() for i in b]
    c = su.build_pool(s, 12)
    assert [i.item_id for i in a if i.item_kind == "simulated"] != [i.item_id for i in c if i.item_kind == "simulated"]
    assert [i.item_id for i in a if i.item_kind == "golden"] != [i.item_id for i in c if i.item_kind == "golden"]
    assert all(i.item_id.startswith("S-11-") for i in a if i.item_kind == "simulated")


def test_first_batch_covers_every_nonempty_cell():
    pool = su.build_pool(su.load_suite("full"), 3)
    cells = {(i.language, i.bucket) for i in pool}
    batch = su.first_batch(pool, 24, 5)
    assert len(batch) == 24
    assert {(i.language, i.bucket) for i in batch} == cells
    assert batch == su.first_batch(pool, 24, 5)
    assert all(i in pool for i in batch)


def test_first_batch_skewed_pool_edge_cases():
    # one big cell and two single-item cells: size 3 still gives each cell one item
    pool = [_item(i) for i in range(50)] + [_item(100, "hindi", "90+"), _item(101, "hinglish", "61-90")]
    b = su.first_batch(pool, 3, 1)
    assert collections.Counter((i.language, i.bucket) for i in b) == {
        ("english", "0-30"): 1, ("hindi", "90+"): 1, ("hinglish", "61-90"): 1}
    # more slots: small cells never exceed their size, total is exact
    b = su.first_batch(pool, 20, 1)
    assert len(b) == 20 and sum(i.language == "hindi" for i in b) == 1
    # fewer slots than cells: exactly `size` distinct cells
    b = su.first_batch(pool, 2, 1)
    assert len(b) == 2 and len({(i.language, i.bucket) for i in b}) == 2
    # size at or above the pool returns everything
    assert su.first_batch(pool, 500, 1) == pool


def test_first_batch_validates_inputs():
    with pytest.raises(SuiteError, match="first_batch size"):
        su.first_batch([_item(1)], 0, 1)
    with pytest.raises(SuiteError, match="seed must be an integer"):
        su.first_batch([_item(1)], 1, "1")  # type: ignore[arg-type]
    with pytest.raises(SuiteError, match="duplicate"):
        su.first_batch([_item(1), _item(1)], 1, 1)


def test_source_type_by_item_kind():
    pool = su.build_pool(SuiteConfig(id="t", golden=3, simulated=3, max_saved_cases=0), 9)
    golden = next(i for i in pool if i.item_kind == "golden")
    sim = next(i for i in pool if i.item_kind == "simulated")
    src = su.borrower_source_for(golden, {}, 1, "scope")
    assert isinstance(src, ScriptSource) and src._turns == golden.payload["turns"]
    acct = next(a for a in datasets.load_accounts() if a["account_id"] == sim.account_id)
    src = su.borrower_source_for(sim, scenario_variables(acct), 1, "scope")
    assert isinstance(src, SimulatedBorrowerSource) and src.scenario.item_id == sim.item_id
    with pytest.raises(SuiteError, match="turns"):
        su.borrower_source_for(golden.model_copy(update={"payload": {}}), {}, 1, "s")
    with pytest.raises(SuiteError, match="invalid scenario payload"):
        su.borrower_source_for(sim.model_copy(update={"payload": {"x": 1}}), {}, 1, "s")


def test_item_seed_ignores_version():
    a = su.item_seed(5, "G-0001", "salt")
    assert a == su.item_seed(5, "G-0001", "salt")
    assert a != su.item_seed(5, "G-0002", "salt") and a != su.item_seed(6, "G-0001", "salt")
    assert a != su.item_seed(5, "G-0001", "other")
    assert 0 <= a < 2**32
    import inspect
    assert list(inspect.signature(su.item_seed).parameters) == ["root_seed", "item_id", "run_salt"]
