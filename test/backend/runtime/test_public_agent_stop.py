# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from redis.exceptions import RedisError, TimeoutError as RedisTimeout
from sqlalchemy.exc import SQLAlchemyError

from contracts.agentos import (
    AgentActiveRun,
    AgentStop,
    CompatibilityStop,
    DebugRunReference,
)
from infrastructure.agentos_identity import ServicePrincipal
from runtime.api import agent_stop

RUN_ID = "a" * 32
ACTOR = ServicePrincipal("user", "tenant")


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(agent_stop, "trusted_identity", lambda: {
        "user_id": ACTOR.user_id, "tenant_id": ACTOR.tenant_id, "kind": "session",
    })
    monkeypatch.setattr(agent_stop, "stop_queued_turn", lambda actor, run_id: False)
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


@pytest.mark.parametrize(("failure", "status"), [
    (False, 404),
    (SQLAlchemyError("database-only"), 503),
    (RedisTimeout("redis-only"), 504),
    (RedisError("redis-only"), 503),
])
def test_creator_stop_checks_ownership_and_maps_store_failure(client, monkeypatch, failure, status):
    control_io = AsyncMock(side_effect=[failure] if failure is False or isinstance(failure, SQLAlchemyError)
                           else [True, failure])
    find = AsyncMock()
    monkeypatch.setattr(agent_stop, "run_blocking", control_io)
    monkeypatch.setattr(agent_stop, "find_active", find)

    response = client.get("/agent/stop/42")

    assert response.status_code == status
    assert "-only" not in response.text
    assert control_io.await_args_list[0].args == ("creator-stop-owner", agent_stop.conversation_belongs_to, 42)
    assert control_io.await_args_list[0].kwargs["tenant_id"] == ACTOR.tenant_id
    assert control_io.await_count == (2 if isinstance(failure, RedisError) else 1)
    find.assert_not_awaited()


def test_numeric_stop_signals_legacy_creator_without_http(client, monkeypatch):
    control_io = AsyncMock(side_effect=[True, True])
    monkeypatch.setattr(agent_stop, "run_blocking", control_io)

    response = client.get("/agent/stop/42", params={"generation": RUN_ID})

    assert response.status_code == 200
    assert response.json()["cancellation_requested"] is True
    assert control_io.await_args.args == (
        "creator-stop", agent_stop.creator_runtime_state_service.cancel_creator_run, ACTOR.user_id, 42, RUN_ID,
    )


def test_pending_first_turn_stops_without_opening_a_journal(client, monkeypatch):
    def stop_queued(actor, run_id):
        assert (actor, run_id) == (ACTOR, RUN_ID)
        return RUN_ID

    stop_run = AsyncMock()
    monkeypatch.setattr(agent_stop, "stop_queued_turn", stop_queued)
    monkeypatch.setattr(agent_stop, "stop_run", stop_run)

    response = client.get(f"/agent/stop/{RUN_ID}")

    assert response.status_code == 200
    assert response.json()["run_status"] == "stopped"
    stop_run.assert_not_awaited()


def test_numeric_stop_cancels_queued_first_turn_before_execution_exists(client, monkeypatch):
    stop_queued = Mock(return_value=RUN_ID)
    active = AsyncMock(return_value=AgentActiveRun(run_id=None))
    monkeypatch.setattr(agent_stop, "_stop_legacy_creator", AsyncMock(return_value=None))
    monkeypatch.setattr(agent_stop, "find_active", active)
    monkeypatch.setattr(agent_stop, "stop_queued_turn", stop_queued)

    response = client.get("/agent/stop/42")

    assert response.status_code == 200
    stop_queued.assert_called_once_with(ACTOR, 42)
    assert response.json()["run_id"] == RUN_ID
    assert response.json()["cancellation_requested"] is True
    active.assert_not_awaited()


def test_numeric_stop_is_idempotent_without_a_queued_or_active_run(client, monkeypatch):
    active = AsyncMock(return_value=AgentActiveRun(run_id=None))
    stop = AsyncMock()
    monkeypatch.setattr(agent_stop, "_stop_legacy_creator", AsyncMock(return_value=None))
    monkeypatch.setattr(agent_stop, "find_active", active)
    monkeypatch.setattr(agent_stop, "stop_run", stop)

    response = client.get("/agent/stop/42")

    assert response.status_code == 200
    assert response.json() == {"status": "success", "message": "No active run found", "already_stopped": True}
    active.assert_awaited_once_with(CompatibilityStop(conversation_id=42), ACTOR)
    stop.assert_not_awaited()


def test_first_turn_stop_store_failure_is_not_a_success(client, monkeypatch):
    monkeypatch.setattr(agent_stop, "stop_queued_turn", Mock(side_effect=SQLAlchemyError("internal")))
    response = client.get(f"/agent/stop/{RUN_ID}")
    assert response.status_code == 503
    assert "internal" not in response.text
