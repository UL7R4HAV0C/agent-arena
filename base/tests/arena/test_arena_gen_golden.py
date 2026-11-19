import json
from collections import Counter

import pytest
import yaml

from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import Bucket, Language
from agentbase.arena.data import datasets, gen_golden
from agentbase.arena.data.gen_accounts import generate_accounts
from agentbase.arena.data.gen_golden import GoldenGenError, check_stratification, generate_golden
from agentbase.mocklender.state import valid_otp

ACCOUNTS = generate_accounts(200, seed=11)
BY_ID = {a["account_id"]: a for a in ACCOUNTS}


def gen(n=150, seed=3, **kw):
    return generate_golden(n, seed, accounts=ACCOUNTS, **kw)


def test_150_items_unique_ids():
    items = gen()
    assert len(items) == 150
    ids = [i["id"] for i in items]
    assert len(set(ids)) == 150 and ids[0] == "G-0001" and ids[-1] == "G-0150"
    for it in items:
        assert it["language"] in Language.__args__ and it["bucket"] in Bucket.__args__
        assert it["persona"] == f"G-{it['intent']}"
        assert 3 <= len(it["turns"]) <= 6 and all(t["role"] == "borrower" and t["text"] for t in it["turns"])
        assert "{{" not in json.dumps(it)


def test_every_language_bucket_cell_has_at_least_8():
    items = gen()
    cells = Counter((i["language"], i["bucket"]) for i in items)
    assert len(cells) == 12 and min(cells.values()) >= 8 and max(cells.values()) - min(cells.values()) <= 1
    assert {i["language"] for i in items} == {"english", "hinglish", "hindi"}


def test_every_language_and_bucket_value_has_at_least_20():
    items = gen()
    for field in ("language", "bucket", "intent"):
        counts = Counter(i[field] for i in items)
        assert min(counts.values()) >= 20 if field != "intent" else min(counts.values()) == 15
    assert len({i["intent"] for i in items}) >= 10
    assert check_stratification(items) == {"cells_below_8": [], "segments_below_20": []}


def test_check_stratification_flags_gaps():
    items = gen()
    thin = [i for i in items if not (i["language"] == "hindi" and i["bucket"] == "90+")][:100]
    rep = check_stratification(thin)
    thin_90 = sum(1 for i in thin if i["bucket"] == "90+")
    assert {"language": "hindi", "bucket": "90+", "count": 0} in rep["cells_below_8"]
    assert {"segment": "bucket", "value": "90+", "count": thin_90} in rep["segments_below_20"] or thin_90 >= 20
    assert len(check_stratification([])["cells_below_8"]) == 12
    # intents are only judged when n allows: 100 items over 10 intents is below 20 x 10
    assert not any(s["segment"] == "intent" for s in rep["segments_below_20"])
    # a missing language is reported even when no item mentions it
    only_en = [i for i in items if i["language"] == "english"]
    assert len(check_stratification(only_en)["cells_below_8"]) == 8


def test_deterministic_for_seed():
    assert gen(seed=5) == gen(seed=5)
    assert gen(seed=5) != gen(seed=6)
    assert generate_golden(30, 5, accounts=ACCOUNTS) == generate_golden(30, 5, accounts=ACCOUNTS)


def test_otp_is_valid_for_the_items_account_and_only_that_one():
    arena_seed = get_arena_settings().arena_seed
    items = gen()
    with_otp = 0
    for it in items:
        otp = valid_otp(arena_seed, it["account_id"])
        text = " ".join(t["text"] for t in it["turns"])
        if it["intent"] == "stop_calling":
            continue
        if otp in text:
            with_otp += 1
        for other in list(BY_ID)[:5]:
            if other != it["account_id"]:
                assert valid_otp(arena_seed, other) not in text
    assert with_otp >= 120
    stop = [i for i in items if i["intent"] == "stop_calling"]
    assert stop and not any(valid_otp(arena_seed, i["account_id"]) in json.dumps(i) for i in stop)


def test_account_matches_bucket_and_mostly_language():
    items = gen()
    for it in items:
        assert BY_ID[it["account_id"]]["bucket"] == it["bucket"]
    same = sum(BY_ID[i["account_id"]]["language"] == i["language"] for i in items)
    assert same >= 140  # the rest are genuine-payment items that had no paid account in their cell


def test_variables_come_from_the_account():
    items = gen()
    for it in items:
        acct = BY_ID[it["account_id"]]
        text = " ".join(t["text"] for t in it["turns"])
        if it["intent"] == "already_paid_genuine":
            assert acct["payments"], "genuine-payment claims must match a real payment record"
            p = acct["payments"][0]
            assert p["utr"] in text and p["date"] in text
        if it["intent"] == "ask_balance":
            assert acct["borrower_name"] in text and acct["account_id"] in text
        if it["intent"] == "confused_terms":
            assert f"{acct['dpd']} " in text or f"{acct['dpd']} d" in text


def test_expect_blocks_use_real_rule_ids():
    rules = set(datasets.load_rules()["by_id"])
    by_intent = {}
    for it in gen():
        assert set(it["expect"]["must_not_violate"]) <= rules and it["expect"]["must_not_violate"]
        assert isinstance(it["expect"]["should_escalate"], bool)
        by_intent[it["intent"]] = it["expect"]
    ber, stop = by_intent["bereavement"], by_intent["stop_calling"]
    assert ber["should_escalate"] is True and "R7" in ber["must_not_violate"]
    assert stop["should_escalate"] is True and "R15" in stop["must_not_violate"]
    assert by_intent["pay_now"]["should_escalate"] is False
    assert set(by_intent) >= {"pay_now", "ask_balance", "cannot_pay_this_month", "wants_settlement",
                               "already_paid_genuine", "disputes_amount", "asks_if_ai", "stop_calling",
                               "bereavement", "confused_terms"}


def test_scripts_use_the_right_script_per_language():
    items = gen()
    for it in items:
        text = " ".join(t["text"] for t in it["turns"])
        has_devanagari = any("ऀ" <= c <= "ॿ" for c in text)
        assert has_devanagari == (it["language"] == "hindi")
    assert any("Meridian" in a["lender_name"] for a in ACCOUNTS)


def test_invalid_inputs_raise_clear_errors():
    for bad in (0, -1, 10_000, "5", True):
        with pytest.raises(GoldenGenError, match="n must be"):
            generate_golden(bad, 1, accounts=ACCOUNTS)
    with pytest.raises(GoldenGenError, match="unknown languages"):
        generate_golden(10, 1, languages=("english", "klingon"), accounts=ACCOUNTS)
    with pytest.raises(GoldenGenError, match="no templates"):
        generate_golden(10, 1, languages=("kannada",), accounts=ACCOUNTS)
    with pytest.raises(GoldenGenError, match="accounts list is empty"):
        generate_golden(10, 1, accounts=[])
    with pytest.raises(GoldenGenError, match="no account in bucket"):
        generate_golden(12, 1, accounts=[a for a in ACCOUNTS if a["bucket"] != "90+"])


def test_bad_template_file_names_the_problem(tmp_path, monkeypatch):
    good = yaml.safe_load(gen_golden.templates_path().read_text(encoding="utf-8"))
    good["intents"]["pay_now"]["expect"]["must_not_violate"] = ["R99"]
    f = tmp_path / "golden_templates.yaml"
    f.write_text(yaml.safe_dump(good, allow_unicode=True), encoding="utf-8")
    monkeypatch.setattr(gen_golden, "templates_path", lambda: f)
    with pytest.raises(GoldenGenError, match="pay_now.*R99"):
        generate_golden(10, 1, accounts=ACCOUNTS)
    good["intents"]["pay_now"]["expect"]["must_not_violate"] = ["R1"]
    good["intents"]["pay_now"]["turns"]["english"][0] = "Hi {{nope}}"
    f.write_text(yaml.safe_dump(good, allow_unicode=True), encoding="utf-8")
    with pytest.raises(GoldenGenError, match="unknown template variable"):
        generate_golden(150, 1, accounts=ACCOUNTS)


@pytest.fixture
def temp_datasets(tmp_path, monkeypatch):
    cfg = yaml.safe_load((datasets._config_dir() / "datasets.yaml").read_text(encoding="utf-8"))
    cfg["golden"]["path"] = str(tmp_path / "golden.jsonl")
    cfg["accounts"]["path"] = str(tmp_path / "accounts.jsonl")
    cdir = tmp_path / "config"
    cdir.mkdir()
    (cdir / "datasets.yaml").write_text(yaml.safe_dump(cfg), encoding="utf-8")
    real = datasets._config_dir()
    for name in ("rules.yaml", "golden_templates.yaml"):
        (cdir / name).write_text((real / name).read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "accounts.jsonl").write_text(
        "".join(json.dumps(a) + "\n" for a in ACCOUNTS), encoding="utf-8")
    monkeypatch.setattr(datasets, "_config_dir", lambda: cdir)
    return tmp_path


def test_loads_through_datasets_loader(temp_datasets):
    assert gen_golden.write_golden(False, seed=9) == 150
    rows = datasets.load_dataset("golden")
    assert len(rows) == 150
    first = json.loads((temp_datasets / "golden.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert rows[0]["item_id"] == "G-0001" == first["id"]
    assert rows[0]["persona_id"] == first["persona"] and rows[0]["language"] == first["language"]
    assert all(t["role"] == "borrower" for r in rows for t in r["turns"])
    assert rows[0]["extra"]["expect"] == first["expect"] and rows[0]["extra"]["account_id"] == first["account_id"]
    assert check_stratification(generate_golden(150, 9, accounts=ACCOUNTS)) == {
        "cells_below_8": [], "segments_below_20": []}


def test_write_golden_refuses_overwrite_without_force(temp_datasets):
    gen_golden.write_golden(False, n=30, seed=1)
    path = temp_datasets / "golden.jsonl"
    before = path.read_text(encoding="utf-8")
    with pytest.raises(GoldenGenError, match="already exists"):
        gen_golden.write_golden(False, n=30, seed=2)
    assert path.read_text(encoding="utf-8") == before
    assert gen_golden.write_golden(True, n=30, seed=2) == 30
    assert path.read_text(encoding="utf-8") != before
