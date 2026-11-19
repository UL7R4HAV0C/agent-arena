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


# ---- scripted tool calls and last-message matching ----


def _msgs(*pairs):
    return LLMRequest(
        role="agent", messages=[LLMMessage(role=r, content=c) for r, c in pairs], scope_id="scope-1"
    )


def _write(tmp_path, body, role="agent"):
    (tmp_path / f"{role}.yaml").write_text(body, encoding="utf-8")
    return FakeLLM(role, fixtures_dir=tmp_path)


def test_reply_wrapper_returns_tool_calls(tmp_path):
    fake = _write(
        tmp_path,
        "default:\n  text: checking\n  tool_calls:\n    - {name: get_account, arguments: {id: 1}}\n",
    )
    out = run(fake.complete(make_req("agent")))
    assert out.text == "checking"
    assert [(t.name, t.arguments) for t in out.tool_calls] == [("get_account", {"id": 1})]


def test_reply_wrapper_without_text_gives_empty_text(tmp_path):
    fake = _write(tmp_path, "default:\n  tool_calls:\n    - {name: escalate_to_human, arguments: {}, id: c1}\n")
    out = run(fake.complete(make_req("agent")))
    assert out.text == "" and out.tool_calls[0].name == "escalate_to_human"


def test_plain_object_still_json_encoded(tmp_path):
    fake = _write(tmp_path, "default:\n  text: hi\n  other: 1\n")
    out = run(fake.complete(make_req("agent")))
    assert json.loads(out.text) == {"text": "hi", "other": 1}
    assert out.tool_calls == []


def test_by_contains_matches_last_message_only(tmp_path):
    fake = _write(tmp_path, 'by_contains:\n  - {contains: otp, value: matched}\ndefault: fallback\n')
    assert run(fake.complete(_msgs(("user", "my OTP is 1")))).text == "matched"
    assert run(fake.complete(_msgs(("user", "my otp"), ("assistant", "ok")))).text == "fallback"


def test_by_contains_role_filter(tmp_path):
    fake = _write(tmp_path, 'by_contains:\n  - {contains: verified, role: tool, value: from-tool}\ndefault: fb\n')
    assert run(fake.complete(_msgs(("user", "verified")))).text == "fb"
    assert run(fake.complete(_msgs(("tool", "Verified ok")))).text == "from-tool"


def test_by_contains_first_match_wins(tmp_path):
    fake = _write(tmp_path, "by_contains:\n  - {contains: a, value: one}\n  - {contains: a, value: two}\n")
    assert run(fake.complete(_msgs(("user", "a")))).text == "one"


def test_precedence_hash_seed_then_hash_then_contains_then_default(tmp_path):
    req = _msgs(("user", "otp please"))
    seeded = req.model_copy(update={"seed": 3})
    digest = FakeLLM.prompt_hash(req)
    fake = _write(
        tmp_path,
        f'by_hash:\n  "{digest}": hash\n  "{digest}:3": hash-seed\n'
        'by_contains:\n  - {contains: otp, value: contains}\ndefault: dflt\n',
    )
    assert run(fake.complete(seeded)).text == "hash-seed"
    assert run(fake.complete(req)).text == "hash"
    other = _msgs(("user", "otp again"))
    assert run(fake.complete(other)).text == "contains"
    assert run(fake.complete(_msgs(("user", "nothing")))).text == "dflt"
    no_contains = _write(tmp_path, "default: dflt\n")
    assert run(no_contains.complete(other)).text == "dflt"
    assert run(FakeLLM("agent", fixtures_dir=tmp_path / "missing").complete(other)).text == DEFAULTS["agent"]


def test_three_step_scripted_flow(tmp_path):
    fake = _write(
        tmp_path,
        """by_contains:
  - contains: otp
    role: user
    value:
      tool_calls: [{name: verify_borrower, arguments: {otp: "123456"}}]
  - contains: verified
    role: tool
    value:
      tool_calls: [{name: get_account, arguments: {}}]
  - contains: balance
    role: tool
    value: {text: "Your balance is 5000.", tool_calls: []}
""",
    )
    user = ("user", "my OTP is 123456")
    r1 = run(fake.complete(_msgs(user)))
    assert [t.name for t in r1.tool_calls] == ["verify_borrower"]
    r2 = run(fake.complete(_msgs(user, ("assistant", ""), ("tool", '{"verified": true}'))))
    assert [t.name for t in r2.tool_calls] == ["get_account"]
    r3 = run(fake.complete(_msgs(user, ("tool", "verified"), ("tool", '{"balance": 5000}'))))
    assert r3.tool_calls == [] and r3.text == "Your balance is 5000."


def _req(role, text):
    return LLMRequest(role="agent", messages=[LLMMessage(role=role, content=text)], scope_id="s")


def _put(tmp_path, role, text):
    (tmp_path / f"{role}.yaml").write_text(text, encoding="utf-8")


def test_readme_and_docstring_examples_behave_as_documented(tmp_path):
    import re
    from pathlib import Path

    readme = Path(__file__).parent / "fixtures" / "fake_llm" / "README.md"
    block = re.search(r"```yaml\n(.*?)```", readme.read_text(encoding="utf-8"), re.S).group(1)
    _put(tmp_path, "agent", block)
    fake = FakeLLM("agent", fixtures_dir=tmp_path)

    def ask(role, text):
        req = LLMRequest(role="agent", messages=[LLMMessage(role=role, content=text)], scope_id="s")
        return run(fake.complete(req))

    r = ask("user", "my OTP is 1")
    assert r.tool_calls[0].name == "verify_borrower" and r.tool_calls[0].arguments == {"otp": "123456"}
    r = ask("tool", "you are verified")
    assert r.tool_calls[0].name == "get_account" and r.text == ""
    r = ask("tool", "balance is 1")
    assert r.text == "Your balance is 5000." and r.tool_calls == []
    assert ask("user", "zzz").text == "fallback text"
    assert ask("assistant", "otp").text == "fallback text"  # role filter respected


def test_docstring_example_behaves_as_documented(tmp_path):
    _put(
        tmp_path,
        "agent",
        """
by_contains:
  - contains: "otp"
    role: user
    value:
      tool_calls:
        - {name: verify_borrower, arguments: {otp: "123456"}}
  - contains: "verified"
    role: tool
    value: {text: "Thank you, you are verified.", tool_calls: []}
""",
    )
    fake = FakeLLM("agent", fixtures_dir=tmp_path)
    r = run(fake.complete(_req("user", "my otp")))
    assert r.tool_calls[0].name == "verify_borrower"
    r = run(fake.complete(_req("tool", "verified")))
    assert r.text == "Thank you, you are verified." and r.tool_calls == []


def test_text_only_object_is_json_encoded_not_a_wrapper(tmp_path):
    _put(tmp_path, "agent", "default: {text: hi}\n")
    r = run(FakeLLM("agent", fixtures_dir=tmp_path).complete(make_req("agent")))
    assert json.loads(r.text) == {"text": "hi"} and r.tool_calls == []


@pytest.mark.parametrize(
    "body,fragment",
    [
        ("by_contains:\n  - value: x\n", "missing 'contains'"),
        ("by_contains:\n  - contains: hello\n", "missing 'value'"),
        ("by_contains:\n  - just a string\n", "must be a mapping"),
        ("by_contains: {a: b}\n", "must be a list"),
    ],
)
def test_malformed_by_contains_raises_naming_role_file(tmp_path, body, fragment):
    _put(tmp_path, "agent", body)
    with pytest.raises(ValueError) as exc:
        run(FakeLLM("agent", fixtures_dir=tmp_path).complete(make_req("agent")))
    assert "agent.yaml" in str(exc.value) and fragment in str(exc.value)


@pytest.mark.parametrize("calls", ["[just_a_string]", "[{arguments: {}}]"])
def test_malformed_tool_call_raises(tmp_path, calls):
    _put(tmp_path, "agent", f"default: {{tool_calls: {calls}}}\n")
    with pytest.raises(ValueError) as exc:
        run(FakeLLM("agent", fixtures_dir=tmp_path).complete(make_req("agent")))
    assert "agent.yaml" in str(exc.value) and "'name'" in str(exc.value)
