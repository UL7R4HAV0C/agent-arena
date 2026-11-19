"""GET /judge/config against the compose Postgres, inside a transaction that always rolls back."""

import asyncio

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import inspect
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from agentbase.arena.api import routes_judge_config
from agentbase.arena.config import get_arena_settings
from agentbase.arena.db import repo, repo_judge
from agentbase.arena.judge import calibration
from agentbase.db.session import engine


@pytest.fixture(autouse=True)
def rolled_back(monkeypatch):
    try:
        names = set(inspect(engine).get_table_names())
    except OperationalError:
        pytest.skip("database not reachable")
    if "arena_judge_configs" not in names:
        pytest.skip("arena migration not applied")
    conn = engine.connect()
    outer = conn.begin()
    monkeypatch.setattr(
        repo,
        "_new_session",
        lambda: Session(bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False),
    )
    yield conn
    outer.rollback()
    conn.close()


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(routes_judge_config.router)
    return TestClient(app)


def test_judge_config_shape_and_defaults(client, monkeypatch):
    async def not_calibrated(h, min_kappa=0.7):
        return False

    monkeypatch.setattr(calibration, "is_calibrated", not_calibrated)
    body = client.get("/judge/config").json()
    assert set(body) == {"judge_config_hash", "frozen", "calibrated", "provider", "model", "ensemble_k"}
    assert body["judge_config_hash"].startswith("sha256:")
    assert body["ensemble_k"] == get_arena_settings().judge_ensemble_k_eval
    assert body["calibrated"] is False


def test_judge_config_reflects_frozen_and_calibrated(client, monkeypatch):
    h = client.get("/judge/config").json()["judge_config_hash"]
    assert asyncio.run(repo_judge.freeze_judge_config(h)) is True

    async def calibrated(hash, min_kappa=0.7):
        return hash == h

    monkeypatch.setattr(calibration, "is_calibrated", calibrated)
    body = client.get("/judge/config").json()
    assert body["frozen"] is True and body["calibrated"] is True
