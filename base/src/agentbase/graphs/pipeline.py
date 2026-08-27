from collections.abc import Callable

from langgraph.graph import END, StateGraph

from agentbase.graphs.state import AgentState

Stage = tuple[str, Callable[[AgentState], dict]]


def build_pipeline(stages: list[Stage]):
    """Build a fixed sequential pipeline graph from an ordered list of (name, fn) stages."""
    graph = StateGraph(AgentState)
    for name, fn in stages:
        graph.add_node(name, fn)

    graph.set_entry_point(stages[0][0])
    for (name, _), (next_name, _) in zip(stages, stages[1:]):
        graph.add_edge(name, next_name)
    graph.add_edge(stages[-1][0], END)

    return graph.compile()
