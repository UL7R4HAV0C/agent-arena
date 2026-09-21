from unittest.mock import patch

from agentbase.config import settings
from agentbase.llm.tracing import enable_tracing


def test_enable_tracing_points_mlflow_at_configured_uri_and_autologs(monkeypatch):
    monkeypatch.setattr(settings, "mlflow_tracking_uri", "http://mlflow-test:5000")

    with (
        patch("agentbase.llm.tracing.mlflow.set_tracking_uri") as set_tracking_uri,
        patch("agentbase.llm.tracing.mlflow.set_experiment") as set_experiment,
        patch("agentbase.llm.tracing.mlflow.langchain.autolog") as autolog,
    ):
        enable_tracing("my-experiment")

    set_tracking_uri.assert_called_once_with("http://mlflow-test:5000")
    set_experiment.assert_called_once_with("my-experiment")
    autolog.assert_called_once()
