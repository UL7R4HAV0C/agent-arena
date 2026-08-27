import pytest

from agentbase.graphs.supervisor import build_supervisor


def research(state: dict) -> dict:
    return {"worker_outputs": [{"worker": "research", "note": "found context"}]}


def analysis(state: dict) -> dict:
    return {"worker_outputs": [{"worker": "analysis", "note": "computed something"}]}


def synthesize(state: dict) -> dict:
    visited = [o["worker"] for o in state["worker_outputs"]]
    return {"result": {"visited": visited}}


def make_router():
    plan = ["research", "analysis", "synthesize"]
    calls = {"i": 0}

    def router(state: dict) -> str:
        step = plan[calls["i"]]
        calls["i"] += 1
        return step

    return router


def test_supervisor_visits_workers_then_synthesizes():
    graph = build_supervisor(
        workers={"research": research, "analysis": analysis},
        router=make_router(),
        synthesize=synthesize,
    )

    final_state = graph.invoke({"input": "case #1", "worker_outputs": []})

    assert final_state["result"] == {"visited": ["research", "analysis"]}


def test_build_supervisor_rejects_reserved_synthesize_worker_name():
    with pytest.raises(ValueError, match="reserved name"):
        build_supervisor(
            workers={"synthesize": research},
            router=make_router(),
            synthesize=synthesize,
        )
