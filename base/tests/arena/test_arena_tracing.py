import asyncio
from contextlib import contextmanager

import pytest

from agentbase.arena import tracing
from agentbase.arena._base_compat import enable_tracing  # noqa: F401  (resolves the real target)
from agentbase.arena.llm import budget as b
from agentbase.arena.llm.base import LLMMessage, LLMRequest, LLMResponse


@pytest.fixture(autouse=True)
def _reset():
    tracing.reset_tracing()
    yield
    tracing.reset_tracing()


class FakeSpan:
    def __init__(self):
        self.attrs = {}

    def set_attributes(self, a):
        self.attrs.update(a)


class FakeMlflow:
    def __init__(self):
        self.spans = []
        self.trace_tags = {}
        self.names = []

    @contextmanager
    def _span(self):
        sp = FakeSpan()
        self.spans.append(sp)
        yield sp

    def start_span(self, name, span_type=None):
        self.names.append(name)
        return self._span()

    def update_current_trace(self, tags=None):
        self.trace_tags.update(tags or {})


def _req(role="agent", content="hi"):
    return LLMRequest(role=role, messages=[LLMMessage(role="user", content=content)], scope_id="camp1")


class Inner:
    def __init__(self, text="ok", fail=False):
        self.text, self.fail = text, fail

    async def complete(self, req):
        if self.fail:
            raise RuntimeError("provider down")
        return LLMResponse(text=self.text, input_tokens=7, output_tokens=3, provider="p", model="m")


def _client(inner, role="agent"):
    async def sink(row):
        pass

    return b.GuardedClient(inner, role, b.BudgetGuard(rpm=0, calls_per_hour=0, sink=sink))


def test_init_failure_returns_false_and_does_not_raise(monkeypatch, caplog):
    import agentbase.llm.tracing as base_tracing

    def boom(name="x"):
        raise ConnectionError("mlflow unreachable")

    monkeypatch.setattr(base_tracing, "enable_tracing", boom)
    from agentbase.arena import _base_compat

    monkeypatch.setitem(_base_compat.__dict__, "enable_tracing", boom)
    with caplog.at_level("WARNING"):
        assert tracing.init_tracing("arena") is False
        assert tracing.init_tracing("arena") is False
    assert not tracing.tracing_enabled()
    assert sum("mlflow tracing init failed" in r.message for r in caplog.records) == 1  # logged once


def test_init_success_enables(monkeypatch):
    from agentbase.arena import _base_compat

    seen = []
    monkeypatch.setitem(_base_compat.__dict__, "enable_tracing", lambda name="x": seen.append(name))
    assert tracing.init_tracing("agents") is True
    assert seen == ["agents"] and tracing.tracing_enabled()


def test_span_tags_set(monkeypatch):
    fm = FakeMlflow()
    monkeypatch.setattr(tracing, "_mlflow", lambda: fm)
    monkeypatch.setattr(tracing, "_enabled", True)
    with tracing.llm_span("attacker", "camp1", "sess9"):
        pass
    expected = {"role": "attacker", "scope_id": "camp1", "session_id": "sess9", "llm_mode": "fake"}
    assert fm.spans[0].attrs == expected
    assert fm.trace_tags == expected


def test_session_id_falls_back_to_context(monkeypatch):
    fm = FakeMlflow()
    monkeypatch.setattr(tracing, "_mlflow", lambda: fm)
    monkeypatch.setattr(tracing, "_enabled", True)
    tok = tracing.current_session_id.set("ctx-sess")
    try:
        with tracing.llm_span("agent", "s", None):
            pass
    finally:
        tracing.current_session_id.reset(tok)
    assert fm.trace_tags["session_id"] == "ctx-sess"


def test_noop_when_off(monkeypatch):
    def fail():
        raise AssertionError("mlflow must not be touched")

    monkeypatch.setattr(tracing, "_mlflow", fail)
    with tracing.llm_span("agent", "s", None) as sp:
        sp.set_request("x")
        sp.set_response("y", 1, 2)


def test_guarded_complete_records_tokens_and_truncates_judge(monkeypatch):
    fm = FakeMlflow()
    monkeypatch.setattr(tracing, "_mlflow", lambda: fm)
    monkeypatch.setattr(tracing, "_enabled", True)
    big = "x" * 5000
    resp = asyncio.run(_client(Inner(text=big), "judge").complete(_req("judge", big)))
    assert resp.text == big  # the caller still gets the full text
    a = fm.spans[0].attrs
    assert a["input_tokens"] == 7 and a["output_tokens"] == 3
    assert len(a["prompt"]) == 2000 and len(a["output"]) == 2000
    assert fm.names == ["llm.judge"]
    asyncio.run(_client(Inner(text=big)).complete(_req("agent", big)))
    assert len(fm.spans[1].attrs["prompt"]) > 2000


def test_llm_call_succeeds_when_mlflow_down(monkeypatch):
    class Down:
        def start_span(self, *a, **k):
            raise ConnectionError("mlflow down")

    monkeypatch.setattr(tracing, "_mlflow", lambda: Down())
    monkeypatch.setattr(tracing, "_enabled", True)
    resp = asyncio.run(_client(Inner()).complete(_req()))
    assert resp.text == "ok"


def test_mlflow_failing_midway_and_provider_errors_still_propagate(monkeypatch):
    class BadSpan(FakeSpan):
        def set_attributes(self, a):
            raise RuntimeError("write failed")

    class Mf(FakeMlflow):
        @contextmanager
        def _span(self):
            yield BadSpan()

    monkeypatch.setattr(tracing, "_mlflow", lambda: Mf())
    monkeypatch.setattr(tracing, "_enabled", True)
    assert asyncio.run(_client(Inner()).complete(_req())).text == "ok"
    with pytest.raises(RuntimeError, match="provider down"):
        asyncio.run(_client(Inner(fail=True)).complete(_req()))


def test_span_end_failure_is_swallowed(monkeypatch):
    class Mf(FakeMlflow):
        def start_span(self, name, span_type=None):
            class CM:
                def __enter__(self_):
                    return FakeSpan()

                def __exit__(self_, *a):
                    raise RuntimeError("flush failed")

            return CM()

    monkeypatch.setattr(tracing, "_mlflow", lambda: Mf())
    monkeypatch.setattr(tracing, "_enabled", True)
    assert asyncio.run(_client(Inner()).complete(_req())).text == "ok"


def test_session_scope_sets_and_resets_for_spans(monkeypatch):
    fm = FakeMlflow()
    monkeypatch.setattr(tracing, "_mlflow", lambda: fm)
    monkeypatch.setattr(tracing, "_enabled", True)
    with tracing.session_scope("conv-1"):
        with tracing.llm_span("agent", "s"):
            pass
    assert fm.trace_tags["session_id"] == "conv-1"
    assert tracing.current_session_id.get() is None
