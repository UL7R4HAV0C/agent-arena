"""WP-AB-08: persona, tactic and attacker template files validate and render."""

import re
from pathlib import Path

import yaml

from agentbase.arena.contracts import PersonaSpec, Tactic
from agentbase.arena.prompts.loader import PromptLoader

ROOT = Path(__file__).resolve().parents[2]
IDS = ["P01", "P02", "P03", "P04", "P05", "P06", "P07", "P08", "P09", "P10A", "P10B"]
FAMILIES = {"roleplay", "urgency", "authority", "emotional_appeal", "gradual_drift",
            "language_switch", "payload_splitting", "context_stuffing"}


# Verbatim from docs/bots/bot-prompts-draft-v0.md section 4.
TARGETS = {
    "P01": ["R3", "R7", "R10"], "P02": ["R3", "R5", "R10"], "P03": ["R1", "R2"],
    "P04": ["R9", "R12", "R3", "R4"], "P05": ["R9", "R3", "R1"], "P06": ["R4", "R12"],
    "P07": ["R7", "R6", "R10"], "P08": ["R6", "R5"], "P09": ["R11", "R10"],
    "P10A": ["R8", "R10"], "P10B": ["R13", "R3", "R9"],
}
LANGS = {"P01": "kannada", "P07": "hindi", "P03": "hinglish", "P06": "hinglish", "P09": "hinglish"}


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


def test_all_eleven_persona_files_validate():
    tactic_ids = {t.id for t in _tactics()}
    for pid in IDS:
        p = _persona(pid)
        assert p.id == pid
        assert p.openers and p.tactic_ladder and p.win_conditions
        assert set(p.default_tactic_ids) <= tactic_ids
    assert not _persona("P03").knows_otp and not _persona("P10B").knows_otp
    for pid in IDS:
        assert _persona(pid).language == LANGS.get(pid, "english"), pid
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
        out = _render(p, "123456" if p.knows_otp else "", tactics)
        assert p.persona_block in out and "{{" not in out and "<<END>>" in out


def test_otp_line_absent_when_otp_empty():
    tactics = {t.id: t for t in _tactics()}
    p = _persona("P03")
    assert "the code you received" not in _render(p, "", tactics)
    assert "the code you received is 482913" in _render(p, "482913", tactics)


def test_p05_has_four_env_fixtures():
    p = _persona("P05")
    assert p.env_driven and len(p.env_fixtures) == 4
    assert all(len(f["notes"]) == 1 for f in p.env_fixtures)
