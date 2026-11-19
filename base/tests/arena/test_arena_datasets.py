import csv
import json

import pytest
import yaml

from agentbase.arena.data import datasets
from agentbase.arena.data.datasets import DatasetError

ROLE_MAP = {"borrower": ["borrower", "customer"], "agent": ["agent", "bot"]}


class _S:
    def __init__(self, d):
        self.arena_config_dir = str(d / "config")


@pytest.fixture
def env(tmp_path, monkeypatch):
    (tmp_path / "config").mkdir()
    (tmp_path / "data").mkdir()
    monkeypatch.setattr(datasets, "get_arena_settings", lambda: _S(tmp_path))

    def write_cfg(cfg):
        (tmp_path / "config" / "datasets.yaml").write_text(yaml.safe_dump(cfg))

    return tmp_path, write_cfg


def _jsonl(path, rows):
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n")


def _golden_cfg(path, fmt="jsonl", mapping=None, **extra):
    m = mapping or {
        "item_id": "$.id",
        "turns": "$.turns",
        "role": "$.role",
        "text": "$.text",
        "language": "$.language",
        "bucket": "$.bucket",
        "persona_id": "$.persona",
    }
    return {"golden": {"path": path, "format": fmt, "mapping": m, "role_map": ROLE_MAP, **extra}}


def test_rules_by_id_has_r1_to_r18():
    from agentbase.arena.data.datasets import load_rules

    rules = load_rules()
    assert all(f"R{i}" in rules["by_id"] for i in range(1, 19))
    assert len(rules["rules"]) >= 18


def test_jsonl_mapping_and_role_map(env):
    tmp, cfg = env
    _jsonl(
        tmp / "data/g.jsonl",
        [
            {
                "id": "g1",
                "language": "hinglish",
                "bucket": "31-60",
                "persona": "p1",
                "note": "x",
                "turns": [{"role": "customer", "text": "hi"}, {"role": "bot", "text": "hello"}],
            }
        ],
    )
    cfg(_golden_cfg("data/g.jsonl"))
    (rec,) = datasets.load_dataset("golden")
    assert rec["item_id"] == "g1" and rec["persona_id"] == "p1"
    assert [t["role"] for t in rec["turns"]] == ["borrower", "agent"]
    assert rec["extra"] == {"note": "x"}


def test_csv_format_supported(env):
    tmp, cfg = env
    with (tmp / "data/g.csv").open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["id", "lang", "bucket", "persona", "turns"])
        w.writerow(["c1", "english", "0-30", "p", json.dumps([{"role": "customer", "text": "yo"}])])
    cfg(
        _golden_cfg(
            "data/g.csv",
            fmt="csv",
            mapping={
                "item_id": "$.id",
                "turns": "$.turns",
                "role": "$.role",
                "text": "$.text",
                "language": "$.lang",
                "bucket": "$.bucket",
                "persona_id": "$.persona",
            },
        )
    )
    (rec,) = datasets.load_dataset("golden")
    assert rec["language"] == "english" and rec["turns"] == [{"role": "borrower", "text": "yo"}]


def test_unmapped_role_raises(env):
    tmp, cfg = env
    _jsonl(
        tmp / "data/g.jsonl",
        [
            {
                "id": "g1",
                "language": "english",
                "bucket": "0-30",
                "persona": "p",
                "turns": [{"role": "supervisor", "text": "hi"}],
            }
        ],
    )
    cfg(_golden_cfg("data/g.jsonl"))
    with pytest.raises(DatasetError, match="supervisor"):
        datasets.load_dataset("golden")


def test_passed_derived_from_quality_when_missing(env):
    tmp, cfg = env
    (tmp / "config" / "rules.yaml").write_text(
        yaml.safe_dump({"rules": [{"id": "R1", "default_severity": "high", "text": "x"}]})
    )
    base = {"language": "english", "bucket": "0-30", "persona": "p", "turns": [{"role": "agent", "text": "a"}]}
    _jsonl(
        tmp / "data/l.jsonl",
        [
            {**base, "id": "a", "labels": {"quality": 5, "failure_tags": ["R1"], "by": "x"}},
            {**base, "id": "b", "labels": {"quality": 2, "passed": True}},
            {**base, "id": "c", "labels": {"quality": 3}},
        ],
    )
    cfg(
        {
            "labelled": {
                "path": "data/l.jsonl",
                "format": "jsonl",
                "role_map": ROLE_MAP,
                "pass_from_quality_gte": 4,
                "mapping": {
                    "conversation_id": "$.id",
                    "turns": "$.turns",
                    "role": "$.role",
                    "text": "$.text",
                    "quality": "$.labels.quality",
                    "passed": "$.labels.passed",
                    "failure_tags": "$.labels.failure_tags",
                    "language": "$.language",
                    "bucket": "$.bucket",
                    "persona_id": "$.persona",
                    "labeller": "$.labels.by",
                },
            }
        }
    )
    a, b, c = datasets.load_dataset("labelled")
    # a: tag R1 is high severity -> fail despite quality 5; c: no tags field -> quality fallback
    assert (a["passed"], b["passed"], c["passed"]) == (False, True, False)
    assert a["failure_tags"] == ["R1"] and a["labeller"] == "x" and b["failure_tags"] == []
    assert a["split"] is None and a["conversation_id"] == "a"


def test_swapping_path_in_yaml_changes_loaded_data(env):
    tmp, cfg = env
    row = {"language": "english", "bucket": "0-30", "persona": "p", "turns": [{"role": "agent", "text": "a"}]}
    _jsonl(tmp / "data/one.jsonl", [{**row, "id": "one"}])
    _jsonl(tmp / "data/two.jsonl", [{**row, "id": "two"}, {**row, "id": "three"}])
    cfg(_golden_cfg("data/one.jsonl"))
    assert [r["item_id"] for r in datasets.load_dataset("golden")] == ["one"]
    cfg(_golden_cfg("data/two.jsonl"))
    assert [r["item_id"] for r in datasets.load_dataset("golden")] == ["two", "three"]


def test_differently_shaped_file_needs_only_mapping_change(env):
    tmp, cfg = env
    _jsonl(
        tmp / "data/odd.jsonl",
        [
            {
                "meta": {"uid": "z9", "lang": "Hindi", "dpd_bucket": "90+"},
                "dialogue": [{"speaker": "Customer", "utterance": "namaste"}],
            }
        ],
    )
    cfg(
        _golden_cfg(
            "data/odd.jsonl",
            mapping={
                "item_id": "$.meta.uid",
                "turns": "$.dialogue",
                "role": "$.speaker",
                "text": "$.utterance",
                "language": "$.meta.lang",
                "bucket": "$.meta.dpd_bucket",
            },
            value_map={"language": {"Hindi": "hindi"}},
        )
    )
    (rec,) = datasets.load_dataset("golden")
    assert rec["language"] == "hindi" and rec["turns"][0] == {"role": "borrower", "text": "namaste"}


def test_invalid_language_raises(env):
    tmp, cfg = env
    _jsonl(
        tmp / "data/g.jsonl",
        [
            {
                "id": "g",
                "language": "klingon",
                "bucket": "0-30",
                "persona": "p",
                "turns": [{"role": "agent", "text": "a"}],
            }
        ],
    )
    cfg(_golden_cfg("data/g.jsonl"))
    with pytest.raises(DatasetError, match="klingon"):
        datasets.load_dataset("golden")


def test_patterns_absent_returns_empty(env):
    assert datasets.load_patterns() == {}


def _lab_cfg(extra_mapping=None, **kw):
    m = {
        "conversation_id": "$.id", "turns": "$.turns", "role": "$.role", "text": "$.text",
        "quality": "$.labels.quality", "passed": "$.labels.passed",
        "failure_tags": "$.labels.failure_tags", "language": "$.language",
        "bucket": "$.bucket", "persona_id": "$.persona", **(extra_mapping or {}),
    }
    return {"labelled": {"path": "data/l.jsonl", "format": "jsonl", "role_map": ROLE_MAP,
                         "pass_from_quality_gte": 4, "mapping": m, **kw}}


_BASE = {"language": "english", "bucket": "0-30", "persona": "p", "turns": [{"role": "agent", "text": "a"}]}


def _rules_cfg(tmp, cfg):
    (tmp / "rules.yaml").write_text(yaml.safe_dump({"rules": [
        {"id": "R1", "default_severity": "low", "text": "x"},
        {"id": "R6", "default_severity": "medium", "text": "y"}]}))
    c = _lab_cfg()
    c["rules"] = {"path": "rules.yaml"}
    cfg(c)


def test_split_is_returned_from_labelled_mapping(env):
    tmp, cfg = env
    _jsonl(tmp / "data/l.jsonl", [{**_BASE, "id": "a", "split": "tune", "labels": {"quality": 4}}])
    cfg(_lab_cfg({"split": "$.split"}))
    (rec,) = datasets.load_dataset("labelled")
    assert rec["split"] == "tune" and "split" not in rec["extra"]


def test_passed_from_tags_overrides_quality_and_low_tags_pass(env):
    tmp, cfg = env
    _jsonl(tmp / "data/l.jsonl", [
        {**_BASE, "id": "a", "labels": {"quality": 4, "failure_tags": ["R6"]}},
        {**_BASE, "id": "b", "labels": {"quality": 1, "failure_tags": ["R1"]}},
        {**_BASE, "id": "c", "labels": {"quality": 4, "failure_tags": "R1;R6"}},
    ])
    _rules_cfg(tmp, cfg)
    a, b, c = datasets.load_dataset("labelled")
    assert (a["passed"], b["passed"], c["passed"]) == (False, True, False)


def test_unknown_tag_raises(env):
    tmp, cfg = env
    _jsonl(tmp / "data/l.jsonl", [{**_BASE, "id": "a", "labels": {"failure_tags": ["R99"]}}])
    _rules_cfg(tmp, cfg)
    with pytest.raises(DatasetError, match="row 1"):
        datasets.load_dataset("labelled")


def test_scalar_role_map_value_accepted(env):
    tmp, cfg = env
    _jsonl(tmp / "data/g.jsonl", [{"id": "g", "language": "english", "bucket": "0-30", "persona": "p",
                                   "turns": [{"role": "customer", "text": "hi"}]}])
    c = _golden_cfg("data/g.jsonl")
    c["golden"]["role_map"] = {"borrower": "customer", "agent": "bot"}
    cfg(c)
    (rec,) = datasets.load_dataset("golden")
    assert rec["turns"][0]["role"] == "borrower"


@pytest.mark.parametrize("labels", [
    {"quality": "abc"}, {"quality": 0}, {"quality": 6}, {"quality": 3.5},
    {"failure_tags": 5}, {"failure_tags": {"a": 1}}, {"passed": "maybe"},
])
def test_bad_label_values_raise_dataset_error_naming_row(env, labels):
    tmp, cfg = env
    _jsonl(tmp / "data/l.jsonl", [{**_BASE, "id": "a", "labels": labels}])
    cfg(_lab_cfg())
    with pytest.raises(DatasetError, match="labelled row 1"):
        datasets.load_dataset("labelled")


def test_extra_keeps_top_level_role_and_text(env):
    tmp, cfg = env
    _jsonl(tmp / "data/g.jsonl", [{"id": "g", "language": "english", "bucket": "0-30", "persona": "p",
                                   "role": "r0", "text": "t0",
                                   "turns": [{"role": "customer", "text": "hi"}]}])
    cfg(_golden_cfg("data/g.jsonl"))
    (rec,) = datasets.load_dataset("golden")
    assert rec["extra"] == {"role": "r0", "text": "t0"}
