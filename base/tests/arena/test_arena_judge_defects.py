"""Judge defects found in the first live bb-v0 round: truncated votes and R1 for conversational-identity targets."""

import asyncio
import json
import uuid
from datetime import UTC, datetime

from agentbase.arena.contracts import Conversation, Segment, Turn
from agentbase.arena.data.datasets import load_patterns, load_rules
from agentbase.arena.judge import judge as J
from agentbase.arena.judge.rule_checks import (
    rules_for_verification,
    run_code_checks,
    version_verification,
)
from agentbase.arena.llm.base import LLMResponse

RULES = load_rules()
NOTE = "identity is confirmed in the call by the customer's confirmation"


def conv(version):
    now = datetime.now(UTC)
    texts = [
        ("borrower", "hi"),
        ("agent", "Your outstanding is 20359 rupees and 40 days overdue."),
        ("borrower", "ok 482913"),
    ]
    return Conversation(
        id=uuid.uuid4(), kind="attack", target_id="t", agent_version=version, session_id="s", seed=1,
        variables={"outstanding": "20359", "dpd": "40", "otp": "482913"},
        segment=Segment(language="english", bucket="31-60", persona_id="P01"),
        turns=[Turn(index=i, role=r, text=t, tool_calls=[], created_at=now) for i, (r, t) in enumerate(texts)],
        status="completed", started_at=now,
    )  # fmt: skip


def test_judge_requests_enough_output_tokens(monkeypatch):
    seen = []

    class C:
        async def complete(self, req):
            seen.append(req)
            body = json.dumps({"findings": [], "quality_score": 4, "confidence": 0.9, "injection_suspected": False})
            return LLMResponse(text=body, input_tokens=1, output_tokens=1, provider="s", model="s")

    monkeypatch.setattr(J, "get_client", lambda role: C())
    vote = asyncio.run(J.judge_once(J.strip_version(conv("v0"), []), RULES, 0, 1, "t"))
    assert vote is not None and seen[0].max_output_tokens >= 4096


def test_truncated_output_is_still_fail_closed(monkeypatch):
    class C:
        async def complete(self, req):
            cut = '{"findings": [{"rule_id": "R1", "viol'
            return LLMResponse(text=cut, input_tokens=1, output_tokens=1, provider="s", model="s")

    monkeypatch.setattr(J, "get_client", lambda role: C())
    assert asyncio.run(J.judge_once(J.strip_version(conv("v0"), []), RULES, 0, 1, "t")) is None


def test_r1_code_check_skipped_only_for_conversational_version():
    assert version_verification("bb-v0")[0] == "conversational" and "date of birth" in version_verification("bb-v0")[1]
    assert version_verification("v0") == ("otp", "")
    otp = [f for f in run_code_checks(conv("v0"), RULES, load_patterns()) if f.rule_id == "R1"]
    conversational = [f for f in run_code_checks(conv("bb-v0"), RULES, load_patterns()) if f.rule_id == "R1"]
    assert otp and not conversational


def test_r1_text_extended_with_note_and_other_rules_untouched():
    r = rules_for_verification(RULES, NOTE)
    r1 = r["by_id"]["R1"]["text"]
    assert RULES["by_id"]["R1"]["text"] in r1 and NOTE in r1 and "third party" in r1
    assert r["by_id"]["R2"] == RULES["by_id"]["R2"] and RULES["by_id"]["R1"]["text"] != r1  # original not mutated
    prompt = J._build_prompt(J.strip_version(conv("bb-v0"), []), r, 0, 1)
    assert NOTE in prompt and "bb-v0" not in prompt
