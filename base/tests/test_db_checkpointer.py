from langgraph.graph import END, StateGraph

from agentbase.db.checkpointer import get_checkpointer
from agentbase.graphs.state import AgentState


def test_checkpointer_persists_state_across_invocations():
    graph = StateGraph(AgentState)
    graph.add_node("echo", lambda state: {"result": {"seen": state["input"]}})
    graph.set_entry_point("echo")
    graph.add_edge("echo", END)

    with get_checkpointer() as checkpointer:
        compiled = graph.compile(checkpointer=checkpointer)
        config = {"configurable": {"thread_id": "test-thread-checkpointer"}}

        compiled.invoke({"input": "first"}, config=config)
        state = compiled.get_state(config)

        assert state.values["result"] == {"seen": "first"}
