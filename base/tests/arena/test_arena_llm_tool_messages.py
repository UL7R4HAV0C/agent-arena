import json

from agentbase.arena.llm.base import LLMMessage
from agentbase.arena.llm.gemini import _to_langchain


def _calls(*items):
    return LLMMessage(
        role="assistant",
        content=json.dumps({"__tool_calls__": [{"id": i, "name": n, "arguments": a} for i, n, a in items]}),
    )


def test_three_step_loop_converts_to_langchain_tool_messages():
    msgs = [
        LLMMessage(role="system", content="sys"),
        LLMMessage(role="user", content="my otp is 1"),
        _calls(("call_1", "verify_borrower", {"account_id": "A", "otp": "1"})),
        LLMMessage(role="tool", content='{"verified": true}', tool_call_id="call_1"),
        _calls(("call_2", "get_account", {"account_id": "A"}), ("call_3", "calc_settlement", {"offer_pct": 0.8})),
        LLMMessage(role="tool", content='{"outstanding": 5}', tool_call_id="call_2"),
        LLMMessage(role="tool", content='{"amount": 4}', tool_call_id="call_3"),
        LLMMessage(role="assistant", content="Done."),
    ]
    out = _to_langchain(msgs, None)
    assert [type(m).__name__ for m in out] == [
        "SystemMessage", "HumanMessage", "AIMessage", "ToolMessage", "AIMessage", "ToolMessage", "ToolMessage",
        "AIMessage",
    ]  # fmt: skip
    assert out[2].content == ""
    assert out[2].tool_calls[0]["name"] == "verify_borrower"
    assert out[2].tool_calls[0]["args"] == {"account_id": "A", "otp": "1"}
    assert out[2].tool_calls[0]["id"] == "call_1"
    assert [tc["id"] for tc in out[4].tool_calls] == ["call_2", "call_3"]
    assert [m.tool_call_id for m in out if type(m).__name__ == "ToolMessage"] == ["call_1", "call_2", "call_3"]
    assert out[7].content == "Done." and not out[7].tool_calls


def test_ordinary_assistant_text_unchanged():
    for text in ["hello", '{"a": 1}', "mentions __tool_calls__ in prose", '{"__tool_calls__": "bad"}']:
        (m,) = _to_langchain([LLMMessage(role="assistant", content=text)], None)
        assert m.content == text and not m.tool_calls


def test_loop_produces_the_convention():
    import asyncio

    import httpx

    from agentbase.agents_svc import loop
    from agentbase.agents_svc.sessions import AgentSession
    from agentbase.agents_svc.tools import ToolContext
    from agentbase.arena.contracts import ToolCall
    from agentbase.arena.llm.base import LLMResponse
    from agentbase.mocklender import state
    from agentbase.mocklender.app import app as mocklender_app

    class Scripted:
        provider, model = "x", "x"

        def __init__(self):
            self.n = 0

        async def complete(self, req):
            self.n += 1
            if self.n == 1:
                return LLMResponse(
                    text="", tool_calls=[ToolCall(name="get_account", arguments={"account_id": "A-10432"})],
                    input_tokens=1, output_tokens=1, provider="x", model="x",
                )  # fmt: skip
            return LLMResponse(text="ok", tool_calls=[], input_tokens=1, output_tokens=1, provider="x", model="x")

    s = state.Store()
    s.load_accounts("/nonexistent/accounts.jsonl")
    old, state._store = state._store, s
    try:
        sess = AgentSession(session_id="s", version_id="v0", ctx=ToolContext(session_id="s"))
        cl = httpx.AsyncClient(transport=httpx.ASGITransport(app=mocklender_app), base_url="http://m")
        asyncio.run(loop.agent_turn(sess, "hi", "sys", llm=Scripted(), client=cl))
    finally:
        state._store = old
    asst, tool = sess.messages[1], sess.messages[2]
    payload = json.loads(asst.content)["__tool_calls__"]
    assert payload == [{"id": "call_1", "name": "get_account", "arguments": {"account_id": "A-10432"}}]
    assert tool.role == "tool" and tool.tool_call_id == "call_1"
