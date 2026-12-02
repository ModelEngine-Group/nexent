# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from contracts.agentos import (
    AgentActiveRun,
    AgentStop,
    CompatibilityStop,
    DebugRunReference,
)
from contracts.errors.exceptions import RuntimeServiceTimeoutError, RuntimeUpstreamError
from infrastructure.agentos_identity import ServicePrincipal
from runtime.api import agent_stop

RUN_ID = "a" * 32
ACTOR = ServicePrincipal("user", "tenant")


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(agent_stop, "trusted_identity", lambda: {
        "user_id": ACTOR.user_id, "tenant_id": ACTOR.tenant_id, "kind": "session",
    })
    app = FastAPI()
    app.include_router(agent_stop.router)
    return TestClient(app)


def test_exact_run_stops_locally(client, monkeypatch):
    stop = AsyncMock(return_value=type("Stopped", (), {
        "run_id": RUN_ID, "status": "running", "cancellation_requested": True,
    })())
    creator = AsyncMock()
    monkeypatch.setattr(agent_stop, "stop_run", stop)
    monkeypatch.setattr(agent_stop, "_stop_legacy_creator", creator)

    response = client.get(f"/agent/stop/{RUN_ID}")

    stop.assert_awaited_once_with(AgentStop(run_id=RUN_ID), ACTOR)
    creator.assert_not_awaited()
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {
        "status": "success", "message": "Run cancellation requested",
        "run_id": RUN_ID, "run_status": "running", "cancellation_requested": True,
    }


def test_debug_run_stops_locally(client, monkeypatch):
    stop = AsyncMock(return_value={"status": "success"})
    monkeypatch.setattr(agent_stop, "stop_run", stop)

    assert client.get(f"/agent/stop/debug-{RUN_ID}").status_code == 200

    stop.assert_awaited_once_with(DebugRunReference(run_id=f"debug-{RUN_ID}"), ACTOR)


@pytest.mark.parametrize(("generation", "stopped", "fallback"), [
    (RUN_ID, True, False),
    (RUN_ID, False, False),
    (RUN_ID, None, False),
    (None, None, True),
])
def test_numeric_stop_respects_creator_generation(client, monkeypatch, generation, stopped, fallback):
    creator = AsyncMock(return_value=stopped)
    active = AsyncMock(return_value=AgentActiveRun(run_id=RUN_ID))
    stop = AsyncMock(return_value=type("Stopped", (), {
        "run_id": RUN_ID, "status": "stopped", "cancellation_requested": False,
    })())
    monkeypatch.setattr(agent_stop, "_stop_legacy_creator", creator)
    monkeypatch.setattr(agent_stop, "find_active", active)
    monkeypatch.setattr(agent_stop, "stop_run", stop)

    response = client.get("/agent/stop/42", params={"generation": generation} if generation else None)

    creator.assert_awaited_once_with(42, generation, ACTOR)
    assert response.status_code == 200
    if fallback:
        active.assert_awaited_once_with(CompatibilityStop(conversation_id=42), ACTOR)
        stop.assert_awaited_once_with(AgentStop(run_id=RUN_ID, conversation_id=42), ACTOR)
        assert response.json()["run_id"] == RUN_ID
    else:
        active.assert_not_awaited()
        stop.assert_not_awaited()
        assert response.json()["cancellation_requested"] is bool(stopped)


@pytest.mark.parametrize("kind", [None, "api_key"])
def test_requires_session_identity(client, monkeypatch, kind):
    monkeypatch.setattr(agent_stop, "trusted_identity", lambda: {"kind": kind} if kind else None)
    stop = AsyncMock()
    monkeypatch.setattr(agent_stop, "stop_run", stop)

    assert client.get(f"/agent/stop/{RUN_ID}").status_code == 401

    stop.assert_not_awaited()


@pytest.mark.parametrize(("error", "status"), [
    (RuntimeServiceTimeoutError("Timeout"), 504),
    (RuntimeUpstreamError(status_code=404, content=b"", headers={}), 404),
    (RuntimeUpstreamError(status_code=401, content=b"service-only", headers={}), 503),
])
def test_management_service_failures_are_mapped(client, monkeypatch, error, status):
    creator = AsyncMock(side_effect=error)
    monkeypatch.setattr(agent_stop.AgentOSClient, "stop_creator_run", creator)

    response = client.get("/agent/stop/42")

    assert response.status_code == status
    assert "service-only" not in response.text
