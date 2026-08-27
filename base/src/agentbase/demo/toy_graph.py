"""Toy end-to-end multi-agent demo proving the base's full stack (LLM, RAG, DB,
supervisor graph, eval) fits together. Replace with the real problem on hackathon day."""

from pathlib import Path

from agentbase.db.models import Account
from agentbase.db.session import get_session
from agentbase.db.tools import sql_query
from agentbase.graphs.state import AgentState
from agentbase.graphs.supervisor import build_supervisor
from agentbase.llm.factory import get_llm
from agentbase.rag.ingest import get_vectorstore, ingest_path
from agentbase.rag.retriever import retrieve
from agentbase.schemas.common import DisclaimerMixin
from agentbase.tools.examples import calculator


class ToyResult(DisclaimerMixin):
    summary: str


TOY_DATA_PATH = str(Path(__file__).parent / "toy_data")
TOY_COLLECTION = "toy_demo_notes"
TOY_ACCOUNT_ID = "TOY-DEMO-001"
TOY_OVERDUE_DAYS = 22
TOY_GRACE_PERIOD_DAYS = 30


def _seed() -> None:
    # ingest_path() is non-idempotent (it always appends), so re-running the
    # demo without this check would duplicate chunks in the Chroma
    # collection on every run, degrading retrieval quality over time. Only
    # ingest when the collection is still empty.
    if get_vectorstore(TOY_COLLECTION)._collection.count() == 0:
        ingest_path(TOY_DATA_PATH, TOY_COLLECTION)
    with get_session() as session:
        existing = session.query(Account).filter_by(account_id=TOY_ACCOUNT_ID).first()
        if not existing:
            session.add(Account(account_id=TOY_ACCOUNT_ID, borrower_name="Asha Rao"))
            session.commit()


def research_worker(state: AgentState) -> dict:
    chunks = retrieve(state["input"], TOY_COLLECTION, k=2)
    return {"worker_outputs": [{"worker": "research", "chunks": [c["text"] for c in chunks]}]}


def lookup_worker(state: AgentState) -> dict:
    rows = sql_query.func(
        "SELECT account_id, borrower_name FROM accounts WHERE account_id = :account_id",
        {"account_id": TOY_ACCOUNT_ID},
    )
    return {"worker_outputs": [{"worker": "lookup", "rows": rows}]}


def analysis_worker(state: AgentState) -> dict:
    days_remaining = int(calculator.invoke({"expression": f"{TOY_GRACE_PERIOD_DAYS} - {TOY_OVERDUE_DAYS}"}))
    return {"worker_outputs": [{"worker": "analysis", "days_remaining_in_grace_period": days_remaining}]}


def make_synthesize():
    llm = get_llm().with_structured_output(ToyResult)

    def synthesize(state: AgentState) -> dict:
        context = "\n".join(str(o) for o in state["worker_outputs"])
        prompt = (
            f"Borrower case: {state['input']}\n\nGathered context:\n{context}\n\n"
            "Summarize the borrower's situation in one sentence and give a confidence "
            "level with a disclaimer note, per the required schema."
        )
        result: ToyResult = llm.invoke(prompt)
        return {"result": result.model_dump()}

    return synthesize


def router(state: AgentState) -> str:
    """State-driven (not closure-counter-driven): picks the next step from how many
    worker outputs have accumulated so far. This makes the compiled graph safely
    re-invokable/reentrant, unlike a closure holding its own call counter."""
    plan = ["research", "lookup", "analysis", "synthesize"]
    return plan[len(state.get("worker_outputs", []))]


def run_toy_demo() -> dict:
    _seed()

    graph = build_supervisor(
        workers={"research": research_worker, "lookup": lookup_worker, "analysis": analysis_worker},
        router=router,
        synthesize=make_synthesize(),
    )

    final_state = graph.invoke({"input": "What is Asha Rao's situation?", "worker_outputs": []})
    return {
        "result": dict(final_state["result"]),
        "worker_count": len(final_state["worker_outputs"]),
    }


if __name__ == "__main__":
    import sys

    from agentbase.eval.runner import print_report, run_eval

    results = run_toy_demo()
    criteria_path = str(Path(__file__).parent / "toy_criteria.yaml")
    outcomes = run_eval(results, criteria_path)
    passed = print_report(outcomes)
    sys.exit(0 if passed else 1)
