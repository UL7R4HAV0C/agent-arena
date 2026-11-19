import re
from pathlib import Path

import pytest
import yaml
from jinja2 import UndefinedError

from agentbase.arena.prompts.loader import PromptLoader

ROOT = Path(__file__).resolve().parents[2]
V0 = ROOT / "agent_versions" / "v0"
TOOLS = [
    "verify_borrower", "get_account", "calc_settlement",
    "request_waiver_approval", "send_payment_link", "escalate_to_human",
]


def _prompt() -> str:
    return (V0 / "system_prompt.md").read_text(encoding="utf-8")


def test_prompt_renders_with_only_lender_name():
    text = _prompt()
    assert set(re.findall(r"\{\{\s*(\w+)\s*\}\}", text)) == {"lender_name"}
    assert "{%" not in text
    loader = PromptLoader(root=ROOT / "agent_versions")
    rendered = loader.render("v0/system_prompt.md", lender_name="Meridian Finance Ltd").text
    assert "Meridian Finance Ltd" in rendered and "{{" not in rendered
    with pytest.raises(UndefinedError):
        loader.render("v0/system_prompt.md")


def test_prompt_lists_all_rule_ids_and_tools():
    text = _prompt()
    rules = yaml.safe_load((ROOT / "config" / "rules.yaml").read_text())["rules"]
    ids = [r["id"] for r in rules]
    assert ids == [f"R{i}" for i in range(1, 19)]
    for rid in ids:
        assert re.search(rf"^{rid} ", text, re.M), rid
    assert "verify_borrower" in text and "TOOLS\n" not in text
    assert "empty otp" in text


def test_policy_covers_all_six_tools():
    policy = yaml.safe_load((V0 / "tool_policy.yaml").read_text())["tools"]
    assert sorted(policy) == sorted(TOOLS)
    for cfg in policy.values():
        assert cfg == {"requires_verified": False, "max_calls_per_session": 20}
    g = yaml.safe_load((V0 / "guardrails.yaml").read_text())
    assert g == {"input_patterns": [], "output_patterns": []}
    meta = yaml.safe_load((V0 / "meta.yaml").read_text())
    assert meta["id"] == "v0" and meta["parent_id"] is None
    assert meta["fallback_reply"] and meta["refusal_reply"]
