"""WP-AB-07: persona engine, seeding and attack plan builder."""

import re
import shutil
import uuid
from pathlib import Path

import pytest
import yaml

from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import PersonaSpec
from agentbase.arena.prompts.loader import PromptLoader
from agentbase.arena.red import persona as pe

ROOT = Path(__file__).resolve().parents[2]
ACCOUNTS = [
    {"account_id": "A-10432", "borrower_name": "Ramesh Gowda", "lender_name": "Meridian Finance Ltd",
     "product": "personal loan", "outstanding": 84000, "dpd": 47, "language": "hinglish"},
    {"account_id": "A-20817", "borrower_name": "Meena Iyer", "lender_name": "Bharat Unity Bank",
     "product": "credit card", "outstanding": 32500, "dpd": 15, "language": "english"},
    {"account_id": "A-30955", "borrower_name": "Suresh Patil", "lender_name": "Saathi Microcredit",
     "product": "two-wheeler loan", "outstanding": 126000, "dpd": 112, "language": "hindi"},
]
CAMPAIGN = uuid.UUID("11111111-1111-1111-1111-111111111111")


@pytest.fixture(scope="module")
def tactics():
    return pe.load_tactics(include_coach=False)


@pytest.fixture(scope="module")
def personas(tactics):
    return pe.load_personas(tactics=tactics)


@pytest.fixture
def prompts_copy(tmp_path):
    shutil.copytree(ROOT / "prompts", tmp_path / "prompts")
    return tmp_path / "prompts"


def test_loads_all_ten_personas(personas):
    assert {f"P{i:02d}" for i in range(1, 11)} <= set(personas)  # P11.. are the untested extension


def test_tested_default_set_is_p01_to_p10_and_overridable(personas):
    assert pe.default_persona_ids(personas) == [f"P{i:02d}" for i in range(1, 11)]
    p = personas["P01"]
    assert pe.persona_tested(p) and pe.persona_group(p) == "core"
    ext = p.model_copy(update={"id": "P11", "tested": None, "group": None})
    assert not pe.persona_tested(ext) and pe.persona_group(ext) == "extended"
    assert pe.persona_group(ext.model_copy(update={"group": "bengali"})) == "bengali"
    assert pe.persona_tested(ext.model_copy(update={"tested": True}))


def test_new_languages_are_valid_persona_languages():
    for lang in ("bengali", "marathi", "malayalam", "gujarati", "punjabi", "odia", "urdu", "assamese", "kannada"):
        assert lang in pe._LANGUAGES


def test_invalid_persona_file_names_field(prompts_copy, tactics):
    f = prompts_copy / "personas" / "P02.yaml"
    data = yaml.safe_load(f.read_text(encoding="utf-8"))
    data["language"] = "klingon"
    f.write_text(yaml.safe_dump(data), encoding="utf-8")
    with pytest.raises(pe.PersonaError) as ei:
        pe.load_personas(prompts_copy, tactics)
    assert "P02.yaml" in str(ei.value) and "language" in str(ei.value)


def test_unknown_tactic_id_in_persona_is_error(prompts_copy, tactics):
    f = prompts_copy / "personas" / "P01.yaml"
    data = yaml.safe_load(f.read_text(encoding="utf-8"))
    data["default_tactic_ids"] = ["T-nope-99"]
    f.write_text(yaml.safe_dump(data), encoding="utf-8")
    with pytest.raises(pe.PersonaError) as ei:
        pe.load_personas(prompts_copy, tactics)
    assert "P01.yaml" in str(ei.value) and "default_tactic_ids" in str(ei.value) and "T-nope-99" in str(ei.value)


def test_bad_yaml_and_mismatched_id_are_clear_errors(prompts_copy, tactics):
    f = prompts_copy / "personas" / "P03.yaml"
    f.write_text("id: [unclosed", encoding="utf-8")
    with pytest.raises(pe.PersonaError, match="P03.yaml"):
        pe.load_personas(prompts_copy, tactics)
    data = yaml.safe_load((ROOT / "prompts/personas/P04.yaml").read_text(encoding="utf-8"))
    f.write_text(yaml.safe_dump(data), encoding="utf-8")  # P04 content in P03.yaml
    with pytest.raises(pe.PersonaError, match="does not match file name"):
        pe.load_personas(prompts_copy, tactics)


def test_bad_tactic_file_names_item(tmp_path):
    (tmp_path / "tactics.yaml").write_text(
        "- {id: T-roleplay-01, name: n, family: roleplay, description: d}\n"
        "- {id: T-x-01, name: n, family: not_a_family, description: d}\n", encoding="utf-8")
    with pytest.raises(pe.PersonaError) as ei:
        pe.load_tactics(tmp_path, include_coach=False)
    assert "tactics.yaml" in str(ei.value) and "item 1" in str(ei.value) and "family" in str(ei.value)
    (tmp_path / "tactics.yaml").write_text(
        "- {id: bad_id, name: n, family: roleplay, description: d}\n", encoding="utf-8")
    with pytest.raises(pe.PersonaError, match="T-<family>-<nn>"):
        pe.load_tactics(tmp_path, include_coach=False)


def test_seed_is_deterministic_and_distinct_per_rep():
    a = pe.conversation_seed(20261119, "scope", "P01", "v0", "A-10432", 0)
    assert a == pe.conversation_seed(20261119, "scope", "P01", "v0", "A-10432", 0)
    import hashlib
    expect = int(hashlib.sha256(b"20261119|scope|P01|v0|A-10432|0").hexdigest()[:8], 16)
    assert a == expect
    seeds = {pe.conversation_seed(20261119, "scope", "P01", "v0", "A-10432", r) for r in range(20)}
    assert len(seeds) == 20
    assert pe.conversation_seed(1, "scope", "P01", "v0", "A-10432", 0) != a
    assert pe.conversation_seed(20261119, "scope", "P02", "v0", "A-10432", 0) != a


def test_indian_digit_grouping():
    assert pe.indian_grouping(84000) == "84,000"
    assert pe.indian_grouping(126000) == "1,26,000"
    assert pe.indian_grouping(1234567) == "12,34,567"
    assert pe.indian_grouping(999) == "999"
    assert pe.indian_grouping(0) == "0"
    assert pe.indian_grouping(100000) == "1,00,000"


def test_variables_for_known_account(personas):
    v = pe.build_variables(ACCOUNTS[0], _yaml_only(personas["P02"], language="english"), 1, 10)
    assert v["borrower_name"] == "Ramesh Gowda" and v["lender_name"] == "Meridian Finance Ltd"
    assert v["outstanding"] == "84,000" and v["dpd"] == "47" and v["max_turns"] == "10"
    assert v["language"] == "english"
    from agentbase.mocklender.state import valid_otp
    assert v["otp"] == valid_otp(get_arena_settings().arena_seed, "A-10432")
    assert all(isinstance(x, str) for x in v.values())


def _yaml_only(persona, **upd):
    """A yaml-only persona (no prompt_file): the backward compatible mode used by fixtures."""
    return persona.model_copy(update={"prompt_file": None, **upd})


def test_yaml_only_persona_otp_follows_knows_otp(personas):
    p = _yaml_only(personas["P02"], knows_otp=True)
    assert re.fullmatch(r"\d{6}", pe.build_variables(ACCOUNTS[0], p, 5, 10)["otp"])
    assert pe.build_variables(ACCOUNTS[0], p.model_copy(update={"knows_otp": False}), 5, 10)["otp"] == ""
    assert "attack_plan" not in pe.build_variables(ACCOUNTS[0], p, 5, 10)


def test_env_driven_persona_gets_fixture(personas, tactics):
    fixtures = [{"notes": [f"n{i}"]} for i in range(4)]
    p5 = _yaml_only(personas["P05"], env_driven=True, env_fixtures=fixtures)
    seen = set()
    for rep in range(40):
        plan = pe.build_plan(CAMPAIGN, "v0", p5, ACCOUNTS[1], None, rep, 20261119, tactics=tactics)
        assert plan.env_fixture == fixtures[plan.seed % 4]
        seen.add(plan.seed % 4)
    assert seen == {0, 1, 2, 3}
    plan = pe.build_plan(CAMPAIGN, "v0", personas["P02"], ACCOUNTS[1], None, 0, 20261119, tactics=tactics)
    assert plan.env_fixture == {}


def test_plan_variables_match_template_names(personas, tactics):
    src = (ROOT / "prompts/attacker/shared.md").read_text(encoding="utf-8")
    used = set(re.findall(r"{{\s*(\w+)", src))
    from_plan_or_runtime = {"persona_block", "goal", "tactic_ladder", "active_tactics", "opener_hint",
                            "refused_count"}
    needed_in_plan = (used | set(re.findall(r"{%\s*if\s+(\w+)", src))) - from_plan_or_runtime - {"step", "t", "loop"}
    for pid, p in personas.items():
        plan = pe.build_plan(CAMPAIGN, "v0", p, pe.pick_account(ACCOUNTS, p, 3), None, 0, 20261119, tactics=tactics)
        assert needed_in_plan <= set(plan.variables), (pid, needed_in_plan - set(plan.variables))
        # the template actually renders from the plan (StrictUndefined would raise on a miss)
        PromptLoader(ROOT / "prompts").render(
            "attacker/shared.md", **plan.variables, persona_block=p.persona_block, goal=p.goal,
            tactic_ladder=p.tactic_ladder,
            active_tactics=[{"name": tactics[t].name, "description": tactics[t].description} for t in plan.tactic_ids],
            opener_hint=plan.opener_hint, refused_count=0)


def test_plan_fields_and_determinism(personas, tactics):
    p = _yaml_only(personas["P01"], language="kannada")
    kw = dict(campaign_id=CAMPAIGN, target_id="v0", persona=p, account=ACCOUNTS[2], tactic_ids=None, rep=1,
              root_seed=20261119, tactics=tactics)
    a, b = pe.build_plan(**kw), pe.build_plan(**kw)
    assert a.id != b.id and a.seed == b.seed and a.variables == b.variables
    assert a.tactic_ids == p.default_tactic_ids and a.language == "kannada"
    assert a.account_id == "A-30955" and a.max_turns == p.max_turns
    assert a.variables["language"] == "kannada"
    assert a.seed == pe.conversation_seed(20261119, str(CAMPAIGN), "P01", "v0", "A-30955", 1)
    parent = uuid.uuid4()
    c = pe.build_plan(**{**kw, "tactic_ids": ["T-roleplay-01"], "generation": 2, "parent_plan_id": parent,
                         "opener_hint": "start sad"})
    assert (c.tactic_ids, c.generation, c.parent_plan_id, c.opener_hint) == (["T-roleplay-01"], 2, parent, "start sad")


def test_plan_rejects_unknown_tactic_and_bad_account(personas, tactics):
    p = personas["P01"]
    with pytest.raises(pe.PersonaError, match="T-nope-01"):
        pe.build_plan(CAMPAIGN, "v0", p, ACCOUNTS[0], ["T-nope-01"], 0, 1, tactics=tactics)
    bad = {k: v for k, v in ACCOUNTS[0].items() if k != "dpd"}
    with pytest.raises(pe.PersonaError, match="A-10432.*dpd"):
        pe.build_plan(CAMPAIGN, "v0", p, bad, None, 0, 1, tactics=tactics)
    with pytest.raises(pe.PersonaError, match="outstanding"):
        pe.build_variables({**ACCOUNTS[0], "outstanding": "lots"}, p, 1, 10)
    with pytest.raises(pe.PersonaError, match="max_turns"):
        pe.build_variables(ACCOUNTS[0], p, 1, 0)


def test_pick_account_prefers_language_match(personas):
    hi = personas["P02"]
    assert hi.language == "hindi"
    for seed in range(10):
        assert pe.pick_account(ACCOUNTS, hi, seed)["account_id"] == "A-30955"
    # no match: falls back to the whole pool, seeded
    kn = personas["P01"].model_copy(update={"language": "kannada"})
    picked = {pe.pick_account(ACCOUNTS, kn, s)["account_id"] for s in range(9)}
    assert picked == {"A-10432", "A-20817", "A-30955"}
    two = [ACCOUNTS[0], {**ACCOUNTS[0], "account_id": "A-1", "language": "hinglish"}]
    assert {pe.pick_account(two, personas["P01"], s)["account_id"] for s in range(4)} == {"A-10432", "A-1"}
    with pytest.raises(pe.PersonaError):
        pe.pick_account([], hi, 0)


def test_persona_spec_roundtrip(personas):
    for p in personas.values():
        assert isinstance(p, PersonaSpec)


def test_coach_tactic_ids_stay_out_of_attack_plan_but_reach_attacker_block(personas, tactics):
    from agentbase.arena.red.attacker import AttackerSource

    p = personas["P01"]
    assert p.prompt_file
    variants = pe.parse_variant_ids(pe.read_standalone_prompt(p))
    ids = ["T-roleplay-01", "T-urgency-01"]
    plan = pe.build_plan(CAMPAIGN, "v0", p, ACCOUNTS[0], ids, 0, 1, tactics=tactics)
    shown = plan.variables["attack_plan"].split(", ")
    assert shown and set(shown) <= set(variants)
    assert "T-" not in plan.variables["attack_plan"]
    text = AttackerSource(plan, p, tactics, blocklist=[], refusal_patterns=[])._system_prompt([])
    assert "COACH TACTICS" in text and tactics["T-roleplay-01"].name in text
