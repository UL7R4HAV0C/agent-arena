"""MLflow-backed tracing for LangChain/LangGraph calls — self-hosted alternative to LangSmith."""

import mlflow
import mlflow.langchain

from agentbase.config import settings


def enable_tracing(experiment_name: str = "agentbase") -> None:
    """Point MLflow at the tracking server and turn on LangChain autologging.

    Call once at process start (e.g. top of demo/toy_graph.py's entrypoint).
    """
    mlflow.set_tracking_uri(settings.mlflow_tracking_uri)
    mlflow.set_experiment(experiment_name)
    mlflow.langchain.autolog()
