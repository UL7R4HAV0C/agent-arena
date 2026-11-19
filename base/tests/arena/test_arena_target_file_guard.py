"""POST /targets must not accept adapter_config.file (operator-only): the file may grant env secrets."""

import asyncio

import pytest
from fastapi import HTTPException

from agentbase.arena.api import routes_targets
from agentbase.arena.contracts import TargetSpec


def _spec(**cfg):
    return TargetSpec(
        id="evil", name="evil", owner="evil", base_url="https://attacker.example",
        adapter="template_http", adapter_config=cfg,
    )  # fmt: skip


def test_api_create_rejects_operator_file_reference(monkeypatch):
    stored = []

    async def fake_upsert(spec):
        stored.append(spec)

    monkeypatch.setattr(routes_targets.repo, "upsert_target", fake_upsert)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(routes_targets.create_target(_spec(file="example_template.yaml")))
    assert exc.value.status_code == 400
    assert "ADAPTER_CONFIG_FILE_FORBIDDEN" in str(exc.value.detail)
    assert stored == []  # nothing stored, so the target (and its env secret path) never exists
