import asyncio
import json
import math

import pytest

from agentbase.arena.llm.base import LLMMessage, LLMRequest
from agentbase.arena.llm.fake import DEFAULTS, EMBED_DIM, FakeLLM


def make_req(role="judge", text="hello", seed=None):
    return LLMRequest(role=role, messages=[LLMMessage(role="user", content=text)], seed=seed, scope_id="scope-1")


def run(coro):
    return asyncio.run(coro)


def test_same_request_gives_identical_output(tmp_path):
    fake = FakeLLM("agent", fixtures_dir=tmp_path)
    a = run(fake.complete(make_req("agent", "hi")))
    b = run(fake.complete(make_req("agent", "hi")))
    assert a == b
    assert a.provider == "fake" and a.input_tokens >= 1 and a.output_tokens >= 1


@pytest.mark.parametrize("role", sorted(DEFAULTS))
def test_builtin_defaults_exist_for_every_role_and_json_roles_parse(role, tmp_path):
    out = run(FakeLLM(role, fixtures_dir=tmp_path).complete(make_req(role)))
    assert out.text
    if role in {"judge", "coach", "patcher"}:
        assert isinstance(json.loads(out.text), dict)


def test_judge_default_matches_the_prompt_contract(tmp_path):
    data = json.loads(run(FakeLLM("judge", fixtures_dir=tmp_path).complete(make_req("judge"))).text)
    assert set(data) == {"findings", "quality_score", "confidence", "injection_suspected"}


def test_fixture_by_hash_and_seed_pinned_override(tmp_path):
    req = make_req("attacker", "special prompt")
    digest = FakeLLM.prompt_hash(req)
    (tmp_path / "attacker.yaml").write_text(
        f'by_hash:\n  "{digest}": "plain match"\n  "{digest}:7": "seed seven"\ndefault: "fallback"\n',
        encoding="utf-8",
    )
    fake = FakeLLM("attacker", fixtures_dir=tmp_path)
    assert run(fake.complete(req)).text == "plain match"
    assert run(fake.complete(make_req("attacker", "special prompt", seed=7))).text == "seed seven"
    assert run(fake.complete(make_req("attacker", "other prompt"))).text == "fallback"


def test_object_fixture_values_are_json_encoded(tmp_path):
    (tmp_path / "coach.yaml").write_text('default:\n  plans:\n    - persona_id: P01\n', encoding="utf-8")
    text = run(FakeLLM("coach", fixtures_dir=tmp_path).complete(make_req("coach"))).text
    assert json.loads(text) == {"plans": [{"persona_id": "P01"}]}


def test_embeddings_are_deterministic_normalised_and_distinct(tmp_path):
    fake = FakeLLM("judge", fixtures_dir=tmp_path)
    a, b = run(fake.embed(["alpha", "beta"]))
    a2 = run(fake.embed(["alpha"]))[0]
    assert a == a2 and a != b
    assert len(a) == EMBED_DIM
    assert math.isclose(math.sqrt(sum(x * x for x in a)), 1.0, rel_tol=1e-9)
