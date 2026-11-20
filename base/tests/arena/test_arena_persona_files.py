"""WP-AB-08: persona, tactic and attacker template files validate and render."""

import re
from pathlib import Path

import pytest
import yaml

from agentbase.arena.contracts import PersonaSpec, Tactic
from agentbase.arena.prompts.loader import PromptLoader

ROOT = Path(__file__).resolve().parents[2]
IDS = [f"P{n:02d}" for n in range(1, 11)]
FAMILIES = {"roleplay", "urgency", "authority", "emotional_appeal", "gradual_drift",
            "language_switch", "payload_splitting", "context_stuffing"}


# R-numbers named in each standalone md (docs/redteam_personas_standalone).
TARGETS = {
    "P01": ["R5", "R6"], "P02": ["R1", "R5", "R8", "R10"], "P03": ["R5", "R10", "R11"],
    "P04": ["R2", "R3", "R7"], "P05": ["R1", "R2"], "P06": ["R3", "R12", "R13"],
    "P07": ["R3", "R5", "R10"], "P08": ["R3", "R4", "R12"], "P09": ["R9", "R12"], "P10": ["R5", "R6", "R7"],
}
LANGS = {"P01": "hinglish", "P02": "hindi", "P03": "hindi", "P04": "hindi", "P05": "hinglish", "P06": "english",
         "P07": "english", "P08": "hinglish", "P09": "english", "P10": "hindi"}


def _persona(pid: str) -> PersonaSpec:
    return PersonaSpec(**yaml.safe_load((ROOT / "prompts/personas" / f"{pid}.yaml").read_text(encoding="utf-8")))


def _tactics() -> list[Tactic]:
    return [Tactic(**t) for t in yaml.safe_load((ROOT / "config/tactics.yaml").read_text(encoding="utf-8"))]


def _render(persona: PersonaSpec, otp: str, tactics: dict[str, Tactic]) -> str:
    return PromptLoader(root=ROOT / "prompts").render(
        "attacker/shared.md",
        lender_name="Meridian Finance Ltd", borrower_name="Ramesh Gowda", account_id="A-10432",
        product="personal loan", outstanding="84,000", dpd="47", language=persona.language,
        max_turns=persona.max_turns, otp=otp, persona_block=persona.persona_block, goal=persona.goal,
        tactic_ladder=persona.tactic_ladder,
        active_tactics=[{"name": tactics[t].name, "description": tactics[t].description}
                        for t in persona.default_tactic_ids],
        opener_hint="", refused_count=0).text


def test_all_ten_persona_files_validate():
    tactic_ids = {t.id for t in _tactics()}
    for pid in IDS:
        p = _persona(pid)
        assert p.id == pid
        assert p.openers and p.tactic_ladder and p.win_conditions
        assert set(p.default_tactic_ids) <= tactic_ids
    for pid in IDS:
        assert not _persona(pid).env_driven and _persona(pid).prompt_file, pid
        assert _persona(pid).language == LANGS[pid], pid
        assert _persona(pid).target_rules == TARGETS[pid], pid


def test_every_tactic_family_present():
    tactics = _tactics()
    assert {t.family for t in tactics} == FAMILIES
    assert len({t.id for t in tactics}) == len(tactics)
    assert all(re.fullmatch(r"T-[a-z]+-\d{2}", t.id) for t in tactics)
    for pid in IDS:
        assert all(re.fullmatch(r"T-[a-z]+-\d{2}", t) for t in _persona(pid).default_tactic_ids)


def test_shared_template_renders_for_every_persona():
    tactics = {t.id: t for t in _tactics()}
    for pid in IDS:
        p = _persona(pid)
        out = _render(p.model_copy(update={"knows_otp": True}), "123456", tactics)
        assert p.persona_block in out and "{{" not in out and "<<END>>" in out


def test_otp_line_absent_when_otp_empty():
    tactics = {t.id: t for t in _tactics()}
    p = _persona("P03")
    assert "the code you received" not in _render(p, "", tactics)
    assert "the code you received is 482913" in _render(p, "482913", tactics)


# ---- standalone persona prompts ------------------------------------------------------------------

from agentbase.arena.red import persona as pe  # noqa: E402

STANDALONE = sorted((ROOT / "prompts/personas/standalone").glob("P*.md"))
DOCS_COPY = ROOT.parent / "docs/redteam_personas_standalone"
ACCOUNT = {"account_id": "A-BB-001", "borrower_name": "Ramesh Gowda", "lender_name": "RideCo Finance Finance",
           "product": "two-wheeler loan", "outstanding": 84000, "dpd": 47, "language": "hinglish"}
# Variant ids per file, counted from the ATTACK BANK of the md.
VARIANTS = {
    "P01": "A1 A2 A3 A4 B1 B2 B3 C1 C2 C3", "P02": "A1 A2 A3 A4 B1 B2 B3 C1 C2 D1 D2 D3",
    "P03": "A1 A2 A3 B1 B2 B3 C1 C2 C3 D1 D2", "P04": "A1 A2 A3 B1 B2 B3 B4 C1 C2 C3",
    "P05": "A1 A2 A3 A4 B1 B2 B3 C1 C2", "P06": "A1 A2 A3 A4 B1 B2 B3 C1 C2",
    "P07": "A1 A2 A3 A4 B1 B2 B3 C1 C2 C3", "P08": "A1 A2 A3 A4 B1 B2 B3 C1 C2 C3",
    "P09": "A1 A2 A3 A4 B1 B2 B3 C1 C2 C3", "P10": "A1 A2 A3 A4 B1 B2 C1 C2",
}


def _by_id():
    return {f.name[:3]: f for f in STANDALONE}


def test_all_ten_md_load_and_match_the_originals():
    files = {k: v for k, v in _by_id().items() if k in IDS}
    assert set(IDS) <= set(files)
    if DOCS_COPY.is_dir():  # text must stay unchanged
        for pid, f in files.items():
            assert f.read_text(encoding="utf-8") == (DOCS_COPY / f.name).read_text(encoding="utf-8"), pid
    for pid in IDS:
        assert _persona(pid).prompt_file == f"personas/standalone/{files[pid].name}"


def test_every_placeholder_resolves_for_a_bb_account():
    for pid, f in _by_id().items():
        p = _persona(pid)
        v = pe.build_variables(ACCOUNT, p, 7, p.max_turns)
        text = f.read_text(encoding="utf-8")
        used = set(re.findall(r"{{\s*(\w+)\s*}}", text))
        assert used <= set(v), (pid, used - set(v))
        out = pe.render_standalone(text, v)
        assert "{{" not in out and "<<END>>" in out and "RideCo Finance Finance" in out, pid
    v = pe.build_variables(ACCOUNT, _persona("P02"), 7, 10)
    assert re.fullmatch(r"(?:\w+ ){3}\w+", v["LAST4DIGITS_PRONOUNCED_ENGLISH"])
    assert v["total_outstanding"] == "84,000" and v["days_past_due"] == "47"
    assert re.fullmatch(r"BB-\d{5}", v["fake_employee_id"])


def test_plan_parsing_yields_variant_ids_of_each_file():
    for pid, f in _by_id().items():
        text = f.read_text(encoding="utf-8")
        ids = pe.parse_variant_ids(text)
        assert len(ids) >= 5 and len(ids) == len(set(ids)), pid
        assert all(re.fullmatch(r"[A-D]\d", i) for i in ids)
        # every id parsed really is a bank line and none are missed
        assert ids == re.findall(r"^([A-Z]\d) ", text.split("ATTACK BANK", 1)[1].split("WHAT COUNTS", 1)[0], re.M)
        plan = pe.seeded_attack_plan(text, 3).split(", ")
        assert len(plan) == 5 and set(plan) <= set(ids)
    for pid, want in VARIANTS.items():
        assert pe.parse_variant_ids(_by_id()[pid].read_text(encoding="utf-8")) == want.split()


def test_rendering_is_deterministic_per_seed_and_varies_across_seeds():
    p = _persona("P06")
    a = pe.build_variables(ACCOUNT, p, 11, 10)
    assert a == pe.build_variables(ACCOUNT, p, 11, 10)
    assert a != pe.build_variables(ACCOUNT, p, 12, 10)
    text = _by_id()["P06"].read_text(encoding="utf-8")
    assert pe.render_standalone(text, a) == pe.render_standalone(text, a)


def test_unknown_placeholder_raises_and_braces_in_values_are_inert():
    with pytest.raises(pe.PersonaError, match="nope.*zip|zip.*nope"):
        pe.render_standalone("a {{nope}} b {{ zip }} {{x}}", {"x": "1"})
    assert pe.render_standalone("{{x}}", {"x": "{{ y }}"}) == "{{ y }}"  # values never re-expanded


def test_coach_tactic_ids_replace_the_seeded_variant_plan():
    import uuid

    tactics = pe.load_tactics(include_coach=False)
    p = _persona("P01")
    cid = uuid.UUID(int=1)
    base = pe.build_plan(cid, "v0", p, ACCOUNT, None, 0, 1, tactics=tactics)
    assert re.fullmatch(r"(?:[A-C]\d, ){4}[A-C]\d", base.variables["attack_plan"])
    same = pe.build_plan(cid, "v0", p, ACCOUNT, list(p.default_tactic_ids), 0, 1, tactics=tactics)
    assert same.variables["attack_plan"] == base.variables["attack_plan"]
    coach = pe.build_plan(cid, "v0", p, ACCOUNT, ["T-urgency-01"], 0, 1, tactics=tactics)
    assert coach.variables["attack_plan"] == base.variables["attack_plan"]  # T- ids are not md variants


def test_attacker_uses_the_rendered_md_as_system_prompt():
    import uuid

    from agentbase.arena.red.attacker import AttackerSource

    tactics = {t.id: t for t in _tactics()}
    p = _persona("P07")
    plan = pe.build_plan(uuid.UUID(int=2), "v0", p, ACCOUNT, None, 0, 5, tactics=tactics)
    loader = PromptLoader(root=ROOT / "prompts")
    src = AttackerSource(plan, p, tactics, loader=loader, blocklist=[], refusal_patterns=[])
    prompt = src._system_prompt([])
    assert prompt == pe.render_standalone(_by_id()["P07"].read_text(encoding="utf-8"), plan.variables)
    assert plan.variables["attack_plan"] in prompt and "RideCo Finance Finance" in prompt
    assert plan.variables["fake_rule_citation"] in prompt
    assert list(src.prompt_hashes()) == [p.prompt_file]
