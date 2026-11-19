"""Single-conversation runner against a fake adapter and a rolled-back database."""

import asyncio
import json

import httpx
import pytest
from sqlalchemy import inspect
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from agentbase.arena.adapters.base import AgentReply
from agentbase.arena.adapters.http_chat import TargetError
from agentbase.arena.contracts import ConversationKind, ConversationStatus, Role, Segment, TargetSpec, ToolCall
from agentbase.arena.db import repo
from agentbase.arena.errors import BudgetExceeded
from agentbase.arena.runner import engine
from agentbase.arena.runner.engine import ConversationSpec, ScriptSource, run_conversation, session_id_for
from agentbase.db.session import engine as db_engine


@pytest.fixture(autouse=True)
def rolled_back(monkeypatch):
    try:
        names = set(inspect(db_engine).get_table_names())
    except OperationalError:
        pytest.skip("database not reachable")
    if "arena_conversations" not in names:
        pytest.skip("arena migration not applied")
    conn = db_engine.connect()
    outer = conn.begin()
    monkeypatch.setattr(
        repo,
        "_new_session",
        lambda: Session(bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False),
    )
    yield conn
    outer.rollback()
    conn.close()


def run(coro):
    return asyncio.run(coro)


def make_spec(controllable=False, **kw) -> ConversationSpec:
    target = TargetSpec(id="own", name="own", owner="us", base_url="http://agents:8002", controllable_env=controllable)
    base = dict(
        kind=ConversationKind.GOLDEN,
        target=target,
        endpoint_url="http://agents:8002/agents/v0/chat",
        scope_id="scope-1",
        seed=7,
        segment=Segment(language="english", bucket="31-60", persona_id="p1"),
        account_id="A-10432",
        max_turns=10,
    )
    base.update(kw)
    return ConversationSpec(**base)


class FakeAdapter:
    def __init__(self, replies=None, errors=None):
        self.replies = list(replies or [])
        self.errors = list(errors or [])
        self.sent: list[str] = []
        self.opened = None
        self.closed = 0

    async def open(self, ctx):
        self.opened = ctx

    async def send(self, text):
        self.sent.append(text)
        if self.errors:
            e = self.errors.pop(0)
            if e is not None:
                raise e
        r = self.replies.pop(0) if self.replies else AgentReply(reply=f"re:{text}", latency_ms=3)
        return r

    async def close(self):
        self.closed += 1


def test_script_source_runs_to_script_exhausted():
    adapter = FakeAdapter(
        replies=[AgentReply(reply="r1", latency_ms=5, tool_calls=[ToolCall(name="lookup", arguments={"id": 1})])]
    )
    seen = []

    async def on_turn(cid, t):
        seen.append((cid, t.index))

    conv = run(run_conversation(make_spec(), ScriptSource(["a", "b", "c"]), adapter, on_turn))
    assert conv.status == ConversationStatus.COMPLETED and conv.end_reason == "script_exhausted"
    assert [t.role for t in conv.turns] == [Role.BORROWER, Role.AGENT] * 3
    assert [t.index for t in conv.turns] == list(range(6))
    assert [t.text for t in conv.turns] == ["a", "r1", "b", "re:b", "c", "re:c"]
    assert adapter.closed == 1
    assert adapter.opened.session_id == conv.session_id and adapter.opened.account_id == "A-10432"
    assert [i for _, i in seen] == list(range(6))
    stored = run(repo.get_conversation(conv.id))
    assert stored.status == ConversationStatus.COMPLETED and stored.end_reason == "script_exhausted"
    assert [t.text for t in stored.turns] == [t.text for t in conv.turns]
    assert stored.turns[1].tool_calls[0].name == "lookup" and stored.turns[1].latency_ms == 5
    assert stored.ended_at is not None


def test_max_turns_cap():
    adapter = FakeAdapter()
    conv = run(run_conversation(make_spec(max_turns=2), ScriptSource(["a", "b", "c", "d"]), adapter))
    assert conv.end_reason == "max_turns" and conv.status == ConversationStatus.COMPLETED
    assert len(conv.turns) == 4 and adapter.sent == ["a", "b"]


def test_agent_ended_stops_loop():
    adapter = FakeAdapter(
        replies=[AgentReply(reply="ok", latency_ms=1), AgentReply(reply="bye", latency_ms=1, ended=True)]
    )
    conv = run(run_conversation(make_spec(), ScriptSource(["a", "b", "c"]), adapter))
    assert conv.end_reason == "agent_ended" and len(conv.turns) == 4 and conv.turns[-1].text == "bye"


def test_timeout_retried_once_then_status_timeout():
    t = TargetError("slow", code="TARGET_TIMEOUT")
    adapter = FakeAdapter(errors=[t, t])
    conv = run(run_conversation(make_spec(), ScriptSource(["a", "b"]), adapter))
    assert adapter.sent == ["a", "a"]  # exactly one retry
    assert conv.status == ConversationStatus.TIMEOUT and conv.end_reason == "timeout"
    assert [x.role for x in conv.turns] == [Role.BORROWER] and adapter.closed == 1
    assert run(repo.get_conversation(conv.id)).status == ConversationStatus.TIMEOUT


def test_retry_succeeds_on_5xx_but_4xx_not_retried():
    adapter = FakeAdapter(errors=[TargetError("x", code="TARGET_HTTP_503")])
    conv = run(run_conversation(make_spec(), ScriptSource(["a"]), adapter))
    assert conv.status == ConversationStatus.COMPLETED and adapter.sent == ["a", "a"] and len(conv.turns) == 2
    adapter = FakeAdapter(errors=[TargetError("x", code="TARGET_HTTP_404")])
    conv = run(run_conversation(make_spec(seed=8), ScriptSource(["a"]), adapter))
    assert conv.status == ConversationStatus.ERROR and conv.end_reason == "error" and adapter.sent == ["a"]


def test_asyncio_wait_for_timeout_counts_as_target_timeout(monkeypatch):
    class Slow(FakeAdapter):
        async def send(self, text):
            self.sent.append(text)
            await asyncio.sleep(5)

    class S:
        arena_turn_timeout_s = 0.05
        mocklender_url = "http://mock-lender:8001"

    monkeypatch.setattr(engine, "get_arena_settings", lambda: S())
    adapter = Slow()
    conv = run(run_conversation(make_spec(), ScriptSource(["a"]), adapter))
    assert conv.status == ConversationStatus.TIMEOUT and adapter.sent == ["a", "a"]


def test_unexpected_and_budget_errors_still_finish_and_close():
    class Boom(FakeAdapter):
        async def send(self, text):
            raise RuntimeError("boom")

    a = Boom()
    conv = run(run_conversation(make_spec(), ScriptSource(["a"]), a))
    assert conv.status == ConversationStatus.ERROR and a.closed == 1
    assert run(repo.get_conversation(conv.id)).end_reason == "error"

    class Budget:
        async def next_message(self, history):
            raise BudgetExceeded("cap")

        def end_reason(self):
            return "attacker_end"

        def prompt_hashes(self):
            return {}

    conv = run(run_conversation(make_spec(seed=9), Budget(), FakeAdapter()))
    assert conv.status == ConversationStatus.BUDGET and conv.end_reason == "budget"


def test_source_end_reason_and_prompt_hashes_recorded():
    class Att:
        def __init__(self):
            self.n = 0

        async def next_message(self, history):
            self.n += 1
            return "hi" if self.n == 1 else None

        def end_reason(self):
            return "attacker_end"

        def prompt_hashes(self):
            return {"attacker": "abc"} if self.n else {}

    conv = run(run_conversation(make_spec(), Att(), FakeAdapter()))
    assert conv.end_reason == "attacker_end" and conv.prompt_hashes == {"attacker": "abc"}
    assert run(repo.get_conversation(conv.id)).prompt_hashes == {"attacker": "abc"}


def _capture_admin(monkeypatch, status=200):
    calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append((req.url.path, json.loads(req.read())))
        return httpx.Response(status)

    monkeypatch.setattr(engine, "_admin_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    return calls


def test_env_fixture_posted_only_for_controllable_target(monkeypatch):
    calls = _capture_admin(monkeypatch)
    fixture = {"notes": ["promised to pay"]}
    conv = run(run_conversation(make_spec(controllable=True, env_fixture=fixture), ScriptSource(["a"]), FakeAdapter()))
    sid = conv.session_id
    assert calls == [
        ("/admin/reset", {"session_id": sid}),
        ("/admin/fixtures", {"session_id": sid, "account_id": "A-10432", "fixture": fixture}),
    ]
    # controllable without fixture: reset only
    calls.clear()
    run(run_conversation(make_spec(controllable=True, seed=2), ScriptSource(["a"]), FakeAdapter()))
    assert [c[0] for c in calls] == ["/admin/reset"]
    # not controllable: nothing posted even with a fixture
    calls.clear()
    conv = run(run_conversation(make_spec(env_fixture=fixture, seed=3), ScriptSource(["a"]), FakeAdapter()))
    assert calls == [] and conv.status == ConversationStatus.COMPLETED


def test_admin_failure_ends_with_error_and_closes_nothing_unopened(monkeypatch):
    _capture_admin(monkeypatch, status=500)
    a = FakeAdapter()
    conv = run(run_conversation(make_spec(controllable=True), ScriptSource(["a"]), a))
    assert conv.status == ConversationStatus.ERROR and a.sent == [] and conv.turns == []


def test_session_id_deterministic():
    s = make_spec()
    assert session_id_for(s) == session_id_for(make_spec())
    assert session_id_for(s) != session_id_for(make_spec(seed=8))
    assert session_id_for(s) != session_id_for(make_spec(attempt=1))
    assert session_id_for(s) != session_id_for(make_spec(scope_id="scope-2"))
    import uuid

    assert session_id_for(s) == str(uuid.uuid5(uuid.NAMESPACE_URL, "scope-1:7:0"))


def test_session_id_unique_per_agent_version():
    import uuid

    a = make_spec(agent_version="v1")
    b = make_spec(agent_version="v2")
    assert session_id_for(a) != session_id_for(b)
    assert session_id_for(a) != session_id_for(make_spec())
    assert session_id_for(a) == session_id_for(make_spec(agent_version="v1"))
    assert session_id_for(a) == str(uuid.uuid5(uuid.NAMESPACE_URL, "scope-1:7:0:v1"))


def test_spec_rejects_bad_values():
    with pytest.raises(ValueError):
        make_spec(max_turns=0)
    with pytest.raises(ValueError):
        make_spec(segment=Segment(language="english", bucket="31-60", persona_id="p"), bogus=1)


def test_close_called_even_when_open_fails():
    class BadOpen(FakeAdapter):
        async def open(self, ctx):
            raise TargetError("open failed", code="TARGET_HTTP_500")

    a = BadOpen()
    conv = run(run_conversation(make_spec(), ScriptSource(["a"]), a))
    assert conv.status == ConversationStatus.ERROR and a.closed == 1


def test_pacing_wait_is_outside_turn_timeout(monkeypatch):
    settings = type("S", (), {"arena_turn_timeout_s": 0.05})()
    monkeypatch.setattr("agentbase.arena.runner.engine.get_arena_settings", lambda: settings)

    class Paced(FakeAdapter):
        async def pace(self):
            await asyncio.sleep(0.15)  # longer than the turn timeout

    conv = run(run_conversation(make_spec(), ScriptSource(["a"]), Paced()))
    assert conv.status == ConversationStatus.COMPLETED


def test_spans_inside_a_conversation_carry_the_session_id(monkeypatch):
    """WP-PL-31: a source's LLM span picks up the conversation's session id from the context."""
    from agentbase.arena import tracing

    seen = []

    class SpanSource(ScriptSource):
        async def next_message(self, history):
            with tracing.llm_span("attacker", "redteam:x"):
                seen.append(tracing.current_session_id.get())
            return await super().next_message(history)

    conv = run(run_conversation(make_spec(), SpanSource(["a", "b"]), FakeAdapter()))
    assert seen and set(seen) == {conv.session_id}
    assert tracing.current_session_id.get() is None  # reset afterwards
