"""Supervisor-workers graph template — a router picks the next worker (or synthesize) each step."""

from collections.abc import Callable

from langgraph.graph import END, StateGraph
from langgraph.graph.state import CompiledStateGraph

from agentbase.graphs.state import AgentState

Worker = Callable[[AgentState], dict]
Router = Callable[[AgentState], str]


def build_supervisor(workers: dict[str, Worker], router: Router, synthesize: Worker) -> CompiledStateGraph:
    """Build a supervisor graph: `router` picks the next worker (by name) or 'synthesize' after each step."""
    if "synthesize" in workers:
        raise ValueError('workers dict cannot contain the reserved name "synthesize"')

    graph = StateGraph(AgentState)

    for name, fn in workers.items():
        graph.add_node(name, fn)
    graph.add_node("synthesize", synthesize)

    routes = {name: name for name in workers}
    routes["synthesize"] = "synthesize"

    graph.set_conditional_entry_point(router, routes)
    for name in workers:
        graph.add_conditional_edges(name, router, routes)
    graph.add_edge("synthesize", END)

    return graph.compile()
