"""Eval and replays play a version against the account its meta pins (bb-v0 -> A-BB-001); others unchanged."""

import pytest

from agentbase.agents_svc.render import render_context
from agentbase.agents_svc.sessions import versions_root
from agentbase.arena.data import datasets
from agentbase.arena.eval import pipeline as pl
from agentbase.arena.eval import suite as su
from agentbase.arena.eval.simulator import Scenario, repin_scenario
from agentbase.arena.red.persona import repin_account

pytestmark = pytest.mark.skipif(not (versions_root() / "bb-v0" / "meta.yaml").is_file(), reason="bb-v0 not present")


def _accounts() -> dict[str, dict]:
    return {a["account_id"]: a for a in datasets.load_accounts()}


def _generic_id() -> str:
    return next(i for i in _accounts() if not i.startswith("A-BB-"))


def _unpinned_version() -> str:
    from agentbase.agents_svc.loop import version_meta

    for p in sorted(versions_root().iterdir()):
        if (p / "meta.yaml").is_file() and not version_meta(p.name).get("account_id"):
            return p.name
    pytest.skip("no unpinned version")


def _scenario(account_id: str) -> su.SuiteItem:
    sc = Scenario(
        item_id="S-1-0001",
        intent="wants_settlement",
        cooperative=True,
        language="english",
        bucket="90+",
        persona_id="p",
        account_id=account_id,
        facts={"partial_amount": "1"},
    )
    return su.SuiteItem(
        item_id=sc.item_id,
        item_kind="simulated",
        language="english",
        bucket="90+",
        persona_id="p",
        account_id=account_id,
        payload=sc.model_dump(mode="json"),
    )


def test_bb_v0_eval_item_uses_pinned_account_simulated():
    accts = _accounts()
    item, variables = pl._item_for_version(_scenario(_generic_id()), accts, "bb-v0")
    assert item.account_id == "A-BB-001"
    assert item.payload["account_id"] == "A-BB-001"
    assert variables["account_id"] == "A-BB-001" and variables["lender_name"] == "RideCo Finance"
    assert variables["borrower_name"] == "Rohit Verma"
    assert item.payload["intent"] == "wants_settlement"
    assert int(item.payload["facts"]["partial_amount"].replace(",", "")) <= 20359


def test_bb_v0_eval_item_uses_pinned_account_golden():
    g = su.SuiteItem(
        item_id="G-1",
        item_kind="golden",
        language="english",
        bucket="90+",
        persona_id="",
        account_id=_generic_id(),
        payload={"turns": ["hello"]},
    )
    item, variables = pl._item_for_version(g, _accounts(), "bb-v0")
    assert item.account_id == "A-BB-001" and variables["lender_name"] == "RideCo Finance"
    assert item.payload == {"turns": ["hello"]}


def test_unpinned_version_keeps_item_account():
    gid = _generic_id()
    item, variables = pl._item_for_version(_scenario(gid), _accounts(), _unpinned_version())
    assert item.account_id == gid and variables["account_id"] == gid


def test_replay_repin():
    gid = _generic_id()
    acct, v = repin_account("bb-v0", gid, {"account_id": gid, "lender_name": "X", "dpd": "5", "outstanding": "9"})
    assert (
        acct == "A-BB-001" and v["lender_name"] == "RideCo Finance" and v["dpd"] == "280" and v["outstanding"] == "20,359"
    )
    same = {"account_id": gid}
    assert repin_account(_unpinned_version(), gid, same) == (gid, same)


def test_repin_scenario_changes_only_account_facts():
    sc = Scenario.model_validate(_scenario(_generic_id()).payload)
    out = repin_scenario(sc, _accounts()["A-BB-001"])
    assert (out.intent, out.language, out.persona_id) == (sc.intent, sc.language, sc.persona_id)


def test_bb_v0_render_for_pinned_account_has_no_placeholder_values():
    from agentbase.agents_svc.loop import version_meta
    from agentbase.agents_svc.render import NA

    ctx = render_context(_accounts()["A-BB-001"], version_meta("bb-v0"))
    assert [k for k, v in ctx.items() if v == NA] == []
    assert ctx["lender_name"] == "RideCo Finance" and ctx["offer"] != NA and ctx["floor"] != NA
    # a generic account lacks the RideCo Finance fields, which is exactly the artefact pinning avoids
    assert any(v == NA for v in render_context(_accounts()[_generic_id()], version_meta("bb-v0")).values())
