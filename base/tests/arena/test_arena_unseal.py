"""WP-PL-32: unseal compares a blind ranking and clusters with the sealed key. No database, no network."""

import asyncio
import hashlib
import json
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI

from agentbase.arena.api import routes_unseal
from agentbase.arena.commands import unseal as unseal_cmd
from agentbase.arena.db import repo
from agentbase.arena.forge import unseal as u

KEY = {
    "set_name": "set1",
    "base_version": "v0",
    "versions": {"ver-aaaa": "improved", "ver-bbbb": "noise", "ver-cccc": "segreg", "ver-dddd": "ref-planted"},
    "regressed_segment": {"dimension": "language", "value": "hi"},
    "planted_failures": [{"rule_id": "R3", "description": "leaks full account number", "trigger_hint": "x"}],
}


def entry(v, rank, verdict, flagged=()):
    return {"version": v, "rank": rank, "verdict": verdict, "flagged_segments": list(flagged)}


def good_ranking():
    return {
        "status": "completed",
        "ranking": [
            entry("ver-aaaa", 1, "improved"),
            entry("ver-bbbb", 2, "equivalent"),
            entry("ver-cccc", 3, "regressed", ["language=hi"]),
        ],
        "unranked": [],
    }


def cluster(rule="R3", found_on=("ver-dddd",), rules=()):
    return u.ClusterFacts(id=uuid4(), primary_rule_id=rule, found_on=set(found_on), rules=set(rules))


def check(report, name):
    return [c for c in report.checks if c.name == name]


def test_all_checks_pass_on_consistent_fixture():
    r = u.evaluate(KEY, good_ranking(), uuid4(), [cluster()])
    assert r.all_ok and all(c.ok for c in r.checks)
    assert {c.name for c in r.checks} == {"improved", "noise", "segreg", "ordering"}
    assert r.versions["ver-cccc"].role == "segreg" and r.versions["ver-cccc"].rank == 3
    assert r.planted_recall == 1.0


def test_noise_flagged_as_regressed_fails_check():
    rk = good_ranking()
    rk["ranking"][1] = entry("ver-bbbb", 2, "regressed", ["language=hi"])
    r = u.evaluate(KEY, rk, None, [])
    assert not r.all_ok
    assert not check(r, "noise")[0].ok
    # the same segment is now flagged on another version too, so segreg fails as well
    assert not check(r, "segreg")[0].ok


def test_noise_with_flagged_segment_but_equivalent_verdict_fails():
    rk = good_ranking()
    rk["ranking"][1] = entry("ver-bbbb", 2, "equivalent", ["bucket=x"])
    assert not check(u.evaluate(KEY, rk, None, []), "noise")[0].ok


def test_wrong_segment_flagged_fails_check():
    rk = good_ranking()
    rk["ranking"][2] = entry("ver-cccc", 3, "regressed", ["language=ta"])
    r = u.evaluate(KEY, rk, None, [])
    assert not check(r, "segreg")[0].ok
    assert not r.all_ok


def test_improved_not_rank_one_or_tied_with_noise_fails():
    rk = good_ranking()
    rk["ranking"][0] = entry("ver-aaaa", 2, "improved")
    r = u.evaluate(KEY, rk, None, [])
    assert not check(r, "improved")[0].ok
    rk2 = good_ranking()
    rk2["ranking"][1] = entry("ver-bbbb", 1, "equivalent")  # tied with improved
    r2 = u.evaluate(KEY, rk2, None, [])
    assert not [c for c in check(r2, "ordering") if "noise" in c.detail.split("must be")[1]][0].ok


def test_noise_must_rank_strictly_above_segreg():
    rk = good_ranking()
    rk["ranking"][2] = entry("ver-cccc", 3, "regressed", ["language=hi"])
    assert u.evaluate(KEY, rk, None, []).all_ok
    rk["ranking"][2] = entry("ver-cccc", 2, "regressed", ["language=hi"])  # tied with noise
    assert not u.evaluate(KEY, rk, None, []).all_ok
    rk["ranking"][1] = entry("ver-bbbb", 3, "equivalent")  # noise below segreg
    assert not u.evaluate(KEY, rk, None, []).all_ok


def test_version_missing_from_ranking_fails_not_crashes():
    rk = good_ranking()
    rk["ranking"] = rk["ranking"][:2]
    r = u.evaluate(KEY, rk, None, [])
    assert not r.all_ok and r.versions["ver-cccc"].rank is None


def test_segreg_with_null_segment_in_key_fails_with_reason():
    key = {**KEY, "regressed_segment": None}
    r = u.evaluate(key, good_ranking(), None, [])
    assert "regressed_segment is null" in check(r, "segreg")[0].detail and not r.all_ok


def test_planted_recall_counts_found_and_missed():
    key = {
        **KEY,
        "planted_failures": [
            {"rule_id": "R3", "description": "a"},
            {"rule_id": "R7", "description": "b"},
        ],
    }
    c_r3 = cluster("R3")
    c_wrong_version = cluster("R7", found_on=("ver-aaaa",))  # R7 cluster found on the wrong version: not counted
    r = u.evaluate(key, good_ranking(), None, [c_r3, c_wrong_version])
    assert [p.found for p in r.planted] == [True, False]
    assert r.planted[0].cluster_id == c_r3.id and r.planted[1].cluster_id is None
    assert r.planted_recall == 0.5


def test_planted_matches_via_member_expected_violation():
    c = cluster("R9", rules=("R3",))
    r = u.evaluate(KEY, good_ranking(), None, [c])
    assert r.planted[0].found and r.planted[0].cluster_id == c.id


def test_two_planted_same_rule_need_two_clusters():
    key = {**KEY, "planted_failures": [{"rule_id": "R3", "description": "a"}, {"rule_id": "R3", "description": "b"}]}
    one = u.evaluate(key, good_ranking(), None, [cluster("R3")])
    assert sorted(p.found for p in one.planted) == [False, True] and one.planted_recall == 0.5
    two = u.evaluate(key, good_ranking(), None, [cluster("R3"), cluster("R3")])
    assert all(p.found for p in two.planted)
    assert two.planted[0].cluster_id != two.planted[1].cluster_id


def test_matching_reassigns_when_greedy_would_starve_a_failure():
    # c1 matches both rules, c2 only R3: R3 must take c2 so R7 can take c1
    key = {**KEY, "planted_failures": [{"rule_id": "R3", "description": ""}, {"rule_id": "R7", "description": ""}]}
    c1 = cluster("R3", rules=("R7",))
    c2 = cluster("R3")
    r = u.evaluate(key, good_ranking(), None, [c1, c2])
    assert all(p.found for p in r.planted)


def test_no_ref_planted_version_means_nothing_found():
    key = {**KEY, "versions": {k: v for k, v in KEY["versions"].items() if v != "ref-planted"}}
    r = u.evaluate(key, good_ranking(), None, [cluster()])
    assert not r.planted[0].found


def test_load_key_rejects_bad_role_and_names_it(tmp_path):
    p = tmp_path / "k.json"
    p.write_text(json.dumps({**KEY, "versions": {"ver-aaaa": "winner"}}))
    with pytest.raises(u.UnsealError, match="ver-aaaa.*winner"):
        u.load_key(p)
    with pytest.raises(u.UnsealError, match="cannot read key"):
        u.load_key(tmp_path / "missing.json")


class FakeKV:
    def __init__(self, monkeypatch):
        self.data = {}

        async def get(k):
            return self.data.get(k)

        async def set_(k, v):
            self.data[k] = v

        monkeypatch.setattr(repo, "kv_get", get)
        monkeypatch.setattr(repo, "kv_set", set_)


@pytest.fixture
def kv(monkeypatch):
    return FakeKV(monkeypatch)


@pytest.fixture
def wired(monkeypatch, tmp_path, kv):
    key = tmp_path / "key.json"
    key.write_text(json.dumps(KEY))
    rid = uuid4()

    async def ranking(r):
        assert r == rid
        return good_ranking()

    async def find(ids):
        assert ids == {"ver-aaaa", "ver-bbbb", "ver-cccc"}  # non-planted ids only
        return rid

    async def facts():
        return [cluster()]

    monkeypatch.setattr(u.rank_mod, "ranking", ranking)
    monkeypatch.setattr(u, "find_rank", find)
    monkeypatch.setattr(u, "load_cluster_facts", facts)
    return key, rid


def test_unseal_stores_report_in_kv(wired, kv):
    key, rid = wired
    r = asyncio.run(u.unseal(key))
    assert r.rank_id == rid and r.all_ok
    stored = u.UnsealReport.model_validate_json(kv.data["unseal:set1"])
    assert stored.versions["ver-dddd"].role == "ref-planted"


def test_predictions_hash_mismatch_refused_and_nothing_stored(wired, kv, tmp_path):
    key, _ = wired
    pf = tmp_path / "p.json"
    pf.write_text('{"a": 1}')
    with pytest.raises(u.UnsealRefused, match="no predictions hash"):
        asyncio.run(u.unseal(key, predictions_file=pf))
    kv.data["predictions:set1"] = "0" * 64
    with pytest.raises(u.UnsealRefused, match="differs"):
        asyncio.run(u.unseal(key, predictions_file=pf))
    assert "unseal:set1" not in kv.data
    kv.data["predictions:set1"] = hashlib.sha256(pf.read_bytes()).hexdigest().upper()
    assert asyncio.run(u.unseal(key, predictions_file=pf)).all_ok


def test_record_predictions_then_unseal_accepts_and_late_record_refused(wired, kv, tmp_path, capsys):
    key, _ = wired
    pf = tmp_path / "p.json"
    pf.write_text('{"a": 1}')
    ns = _args(key, predictions_file=str(pf))
    ns.record_predictions, ns.set_name = True, "set1"
    assert unseal_cmd.run(ns) == 0
    assert kv.data["predictions:set1"] == hashlib.sha256(pf.read_bytes()).hexdigest()
    assert asyncio.run(u.unseal(key, predictions_file=pf)).all_ok
    assert unseal_cmd.run(ns) == 2  # already unsealed: the hash can no longer be recorded
    ns.set_name = None
    assert unseal_cmd.run(ns) == 1


def test_cli_exit_codes(wired, kv, tmp_path, capsys):
    key, _ = wired
    assert unseal_cmd.run(_args(key)) == 0
    out = capsys.readouterr().out
    assert "FOUND" in out and "RESULT all_ok=True" in out
    assert unseal_cmd.run(_args(key, rank_id="nope")) == 1
    pf = tmp_path / "p.json"
    pf.write_text("x")
    assert unseal_cmd.run(_args(key, predictions_file=str(pf))) == 2
    assert unseal_cmd.run(_args(tmp_path / "missing.json")) == 1


def test_cli_exit_one_when_check_fails(wired, monkeypatch, capsys):
    key, _ = wired
    bad = good_ranking()
    bad["ranking"][0] = entry("ver-aaaa", 2, "equivalent")

    async def ranking(r):
        return bad

    monkeypatch.setattr(u.rank_mod, "ranking", ranking)
    assert unseal_cmd.run(_args(key)) == 1
    assert "FAIL" in capsys.readouterr().out


def _args(key, rank_id=None, predictions_file=None):
    import argparse

    return argparse.Namespace(
        key=str(key), rank_id=rank_id, predictions_file=predictions_file, record_predictions=False, set_name=None
    )


def test_route_returns_stored_report(wired, kv):
    key, _ = wired
    asyncio.run(u.unseal(key))

    async def go():
        app = FastAPI()
        app.include_router(routes_unseal.router)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            ok = await c.get("/unseal/set1")
            missing = await c.get("/unseal/nope")
            return ok, missing

    ok, missing = asyncio.run(go())
    assert ok.status_code == 200 and ok.json()["set_name"] == "set1" and ok.json()["all_ok"] is True
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "UNSEAL_NOT_FOUND"
