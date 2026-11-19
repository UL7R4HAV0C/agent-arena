import json
from collections import Counter

import pytest
import yaml

from agentbase.arena.cli import main
from agentbase.arena.contracts import Bucket, Language
from agentbase.arena.data import datasets
from agentbase.arena.data.gen_accounts import AccountGenError, bucket_for_dpd, generate_accounts


def test_deterministic_for_seed():
    a = generate_accounts(200, seed=7)
    assert a == generate_accounts(200, seed=7)
    assert a != generate_accounts(200, seed=8)
    assert len(a) == 200


def test_bucket_matches_dpd_and_all_buckets_present():
    accts = generate_accounts(200, seed=1)
    for a in accts:
        assert a["bucket"] == bucket_for_dpd(a["dpd"]) and a["bucket"] in Bucket.__args__
        assert a["language"] in Language.__args__
    counts = Counter(a["bucket"] for a in accts)
    assert set(counts) == set(Bucket.__args__)
    assert all(c >= 40 for c in counts.values())  # >= 20% of 200
    edges = [bucket_for_dpd(d) for d in (0, 30, 31, 60, 61, 90, 91)]
    assert edges == ["0-30", "0-30", "31-60", "31-60", "61-90", "61-90", "90+"]
    with pytest.raises(AccountGenError):
        bucket_for_dpd(-1)
    langs = Counter(a["language"] for a in accts)
    assert langs["hinglish"] == 70 and langs["english"] == 60 and langs["hindi"] == 50
    assert langs["kannada"] + langs["tamil"] + langs["telugu"] == 20
    paid = sum(1 for a in accts if a["payments"])
    assert paid == 30 and all(len(a["payments"]) <= 1 for a in accts)
    assert all(a["notes"] == [] for a in accts if a["account_id"] != "A-10432")


def test_reference_account_present():
    for seed in (None, 3):
        a = {x["account_id"]: x for x in generate_accounts(50, seed=seed)}["A-10432"]
        got = (a["borrower_name"], a["product"], a["outstanding"], a["dpd"])
        assert got == ("Ramesh Gowda", "personal loan", 84000, 47)
        assert a["lender_name"] == "Meridian Finance Ltd" and a["lender_type"] == "nbfc" and a["bucket"] == "31-60"
    assert [x["account_id"] for x in generate_accounts(1, seed=1)] == ["A-10432"]


def test_three_lenders_and_unique_ids():
    accts = generate_accounts(200, seed=5)
    ids = [a["account_id"] for a in accts]
    assert len(set(ids)) == 200 and all(i.startswith("A-1") and len(i) == 7 for i in ids)
    pairs = {(a["lender_name"], a["lender_type"]) for a in accts}
    assert pairs == {("Meridian Finance Ltd", "nbfc"), ("Bharat Unity Bank", "bank"), ("Saathi Microcredit", "mfi")}
    assert all(isinstance(a["outstanding"], int) and a["outstanding"] > 0 for a in accts)


def test_invalid_n_raises_clear_error():
    for bad in (0, -3, 10_000, "5"):
        with pytest.raises(AccountGenError, match="n must be"):
            generate_accounts(bad)  # type: ignore[arg-type]


@pytest.fixture
def env(tmp_path, monkeypatch):
    (tmp_path / "config").mkdir()
    (tmp_path / "data").mkdir()
    (tmp_path / "config" / "datasets.yaml").write_text(yaml.safe_dump({"accounts": {"path": "data/accounts.jsonl"}}))

    class S:
        arena_config_dir = str(tmp_path / "config")

    monkeypatch.setattr(datasets, "get_arena_settings", lambda: S())
    return tmp_path


def test_seed_data_refuses_overwrite_without_force(env, capsys):
    out = env / "data" / "accounts.jsonl"
    assert main(["seed-data", "--accounts", "30", "--golden", "0"]) == 0
    first = out.read_text()
    assert len(first.splitlines()) == 31 and json.loads(first.splitlines()[0])["account_id"].startswith("A-1")
    out.write_text("sentinel\n")
    assert main(["seed-data", "--accounts", "30", "--golden", "0"]) == 1
    assert out.read_text() == "sentinel\n"
    assert "--force" in capsys.readouterr().err
    assert main(["seed-data", "--accounts", "30", "--golden", "0", "--force"]) == 0
    assert out.read_text() == first  # default seed is fixed
    assert len(datasets.load_accounts()) == 31
    assert main(["seed-data", "--accounts", "0", "--golden", "0", "--force"]) == 1


def test_seed_data_checks_golden_target_before_writing_accounts(env, capsys):
    (env / "config" / "datasets.yaml").write_text(
        yaml.safe_dump({"accounts": {"path": "data/accounts.jsonl"}, "golden": {"path": "data/golden.jsonl"}})
    )
    (env / "data" / "golden.jsonl").write_text("sentinel\n")
    assert main(["seed-data", "--accounts", "30", "--golden", "5"]) == 1
    assert not (env / "data" / "accounts.jsonl").exists()  # nothing written when the golden file blocks the run
    assert "--force" in capsys.readouterr().err
    assert (env / "data" / "golden.jsonl").read_text() == "sentinel\n"


def test_seed_data_passes_golden_count(env, monkeypatch):
    from agentbase.arena.data import gen_golden

    (env / "config" / "datasets.yaml").write_text(
        yaml.safe_dump({"accounts": {"path": "data/accounts.jsonl"}, "golden": {"path": "data/golden.jsonl"}})
    )
    calls = []
    monkeypatch.setattr(gen_golden, "write_golden", lambda force=False, n=150, seed=None: calls.append(n) or n)
    assert main(["seed-data", "--accounts", "30", "--golden", "7"]) == 0
    assert calls == [7]
