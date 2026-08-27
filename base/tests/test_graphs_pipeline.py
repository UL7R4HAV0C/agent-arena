import pytest

from agentbase.graphs.pipeline import build_pipeline


def stage_one(state: dict) -> dict:
    return {"worker_outputs": [{"stage": "one", "note": f"saw input: {state['input']}"}]}


def stage_two(state: dict) -> dict:
    return {"result": {"final": True, "stage_count": len(state["worker_outputs"])}}


def test_pipeline_runs_stages_in_order():
    graph = build_pipeline([("stage_one", stage_one), ("stage_two", stage_two)])

    final_state = graph.invoke({"input": "hello", "worker_outputs": []})

    assert final_state["worker_outputs"] == [{"stage": "one", "note": "saw input: hello"}]
    assert final_state["result"] == {"final": True, "stage_count": 1}


def test_build_pipeline_rejects_empty_stages():
    with pytest.raises(ValueError, match="at least one stage"):
        build_pipeline([])
