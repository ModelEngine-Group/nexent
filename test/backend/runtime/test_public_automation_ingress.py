# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from contracts.agentos import AgentRunReference, AgentStop, PreparedAgentRun
from contracts.automation_ingress import AutomationManualCompletion
from contracts.constants import environment
from contracts.errors.exceptions import RuntimeServiceTimeoutError, RuntimeUpstreamError
from gateway.identity.downstream import IDENTITY_HEADER, sign_identity
from gateway.identity.middleware import GatewayIdentityMiddleware
from infrastructure.agentos_client import AgentOSClient
from infrastructure.agentos_identity import ServicePrincipal
from management.api.agent import automation_ingress
from runtime.api import agent_automation

PATH = "/api/agent/automations/runs/42/cancel"
ACTOR = ServicePrincipal("actor", "tenant")
RUN_ID = "a" * 32


@pytest.mark.asyncio
@pytest.mark.parametrize(("failure", "remaining", "outcome"), [
    (agent_automation.AgentRunConcurrencyExceededError(), 10, "rejected"),
    (HTTPException(409, detail={"code": "AGENTOS_RUN_ALREADY_ACTIVE"}), 10, "skipped"),
    (HTTPException(422), 10, "rejected"),
    (HTTPException(503), 10, None),
    (None, 0, "timeout"),
])
async def test_manual_admission_classifies_known_rejections_and_stops_on_deadline(mocker, failure, remaining, outcome):
    manager = SimpleNamespace(complete_automation_run=AsyncMock(return_value={"status": "terminal"}))
    reference = AgentRunReference(run_id=RUN_ID, conversation_id=7)
    run = {"run_id": 42, "status": "RUNNING"}
    prepared = SimpleNamespace(run=run, snapshot=reference, remaining_seconds=remaining)
    if remaining == 0:
        async def admit(*args):
            await asyncio.sleep(1)

        mocker.patch.object(agent_automation, "start_prepared_run", side_effect=admit)
    else:
        mocker.patch.object(agent_automation, "start_prepared_run", side_effect=failure)
    stop = mocker.patch.object(agent_automation, "stop_run", side_effect=HTTPException(404))

    result = await agent_automation._run_manual_task(manager, prepared, ACTOR)

    if outcome is None:
        assert result is run
        manager.complete_automation_run.assert_not_awaited()
    else:
        assert result == {"status": "terminal"}
        manager.complete_automation_run.assert_awaited_once_with(
            AutomationManualCompletion(run_id=42, reference=reference, outcome=outcome), "actor", "tenant",
        )
    if outcome == "timeout":
        stop.assert_awaited_once_with(AgentStop(**reference.model_dump(), prevent_start=True), ACTOR)
    else:
        stop.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("receipt", [None, AgentRunReference(run_id="b" * 32, conversation_id=7)])
async def test_manual_task_does_not_complete_when_no_owned_admission_exists(mocker, receipt):
    manager = SimpleNamespace(complete_automation_run=AsyncMock())
    reference = AgentRunReference(run_id=RUN_ID, conversation_id=7)
    run = {"run_id": 42, "status": "RUNNING"}
    prepared = SimpleNamespace(run=run, snapshot=reference if receipt else None, remaining_seconds=10)
    start = mocker.patch.object(agent_automation, "start_prepared_run", return_value=receipt)

    assert await agent_automation._run_manual_task(manager, prepared, ACTOR) is run

    assert start.await_count == int(receipt is not None)
    manager.complete_automation_run.assert_not_awaited()


@pytest.mark.parametrize(("failure", "status"), [
    (RuntimeServiceTimeoutError("slow"), 503),
    (RuntimeUpstreamError(401, b"internal token", {}), 503),
    (RuntimeUpstreamError(409, b"known conflict", {"Retry-After": "1"}), 409),
])
@pytest.mark.parametrize("cancel", [False, True])
def test_public_automation_routes_map_service_errors(mocker, failure, status, cancel):
    mocker.patch.object(agent_automation, "trusted_identity",
                        return_value={"kind": "session", "user_id": "actor", "tenant_id": "tenant"})
    manager = SimpleNamespace(prepare_automation_run=AsyncMock(side_effect=failure),
                              cancel_automation_run=AsyncMock(side_effect=failure))
    mocker.patch.object(agent_automation, "_management_client", return_value=manager)
    app = FastAPI()
    app.include_router(agent_automation.router)
    path = "/agent/automations/" + ("runs/42/cancel" if cancel else "8/run")

    with TestClient(app) as client:
        result = client.post(path)

    assert result.status_code == status
    if status == 409:
        assert result.content == b"known conflict"
        assert result.headers["retry-after"] == "1"
    else:
        assert result.json() == {"detail": "Automation service is unavailable"}


@pytest.mark.parametrize("won", [True, False])
def test_runtime_cancels_only_when_management_wins_the_state_transition(monkeypatch, mocker, won):
    monkeypatch.setattr(environment, "JWT_SECRET", "automation-cancel-test")
    management = FastAPI(root_path="/api")
    management.include_router(automation_ingress.router)
    runtime = FastAPI(root_path="/api")
    runtime.include_router(agent_automation.router)
    runtime.add_middleware(GatewayIdentityMiddleware, audience="runtime", required=True)
    manager = AgentOSClient(
        "http://management", lambda **options: httpx.AsyncClient(transport=httpx.ASGITransport(app=management), **options),
    )
    monkeypatch.setattr(agent_automation, "_management_client", lambda: manager)

    async def inline(_task, fn, *args, lane, owner):
        assert (lane, owner) == ("control-io", "management")
        return fn(*args)

    active = {"run_id": 42, "conversation_id": 7, "runtime_run_id": RUN_ID, "projection_message_index": 2}
    result = {**active, "status": "CANCELED" if won else "SUCCEEDED"}
    prepare = mocker.patch.object(
        automation_ingress.agent_automation_facade, "prepare_run_cancellation",
        return_value=(result, active if won else None),
    )
    stop = AsyncMock()
    monkeypatch.setattr(automation_ingress, "run_blocking", inline)
    monkeypatch.setattr(agent_automation, "stop_run", stop)

    identity = {"kind": "session", "user_id": ACTOR.user_id, "tenant_id": ACTOR.tenant_id}
    with TestClient(runtime) as client:
        assert client.post(PATH).status_code == 401
        headers = {IDENTITY_HEADER: sign_identity(identity, "runtime", "POST", PATH, b"")}
        response = client.post(PATH, headers=headers)
    assert response.status_code == 200
    assert response.headers["X-AgentOS-Run-ID"] == RUN_ID
    expected = {key: value for key, value in result.items() if key != "projection_message_index"}
    assert response.json() == {"code": 0, "message": "success", "data": expected}
    prepare.assert_called_once_with(42, "tenant", "actor")
    if won:
        stop.assert_awaited_once_with(AgentStop(run_id=RUN_ID, conversation_id=7, prevent_start=True), ACTOR)
    else:
        stop.assert_not_awaited()


def test_runtime_admits_manual_automation_before_management_projects(monkeypatch, mocker):
    monkeypatch.setattr(environment, "JWT_SECRET", "automation-manual-test")
    management = FastAPI(root_path="/api")
    management.include_router(automation_ingress.router)
    runtime = FastAPI(root_path="/api")
    runtime.include_router(agent_automation.router)
    runtime.add_middleware(GatewayIdentityMiddleware, audience="runtime", required=True)
    manager = AgentOSClient(
        "http://management", lambda **options: httpx.AsyncClient(transport=httpx.ASGITransport(app=management), **options),
    )
    monkeypatch.setattr(agent_automation, "_management_client", lambda: manager)

    async def inline(_task, fn, *args, **_kwargs):
        return fn(*args)

    monkeypatch.setattr(automation_ingress, "run_blocking", inline)
    snapshot = PreparedAgentRun.model_validate({
        "run_id": RUN_ID, "conversation_id": 7, "mode": "nexent",
        "resource": {"agent_id": 5, "version_no": 2, "name": "agent", "description": "", "prompt_templates": {}},
        "models": {"llm": {"model_id": 11, "alias": "llm", "revision": "rev"}},
        "input": {"query": "run"},
    })
    task = {"task_id": 8}
    active = {"task_id": 8, "run_id": 42, "runtime_run_id": RUN_ID, "status": "RUNNING", "projection_message_index": 2}
    terminal = {**active, "status": "SUCCEEDED", "assistant_message_id": 9}
    task_lookup = mocker.patch.object(automation_ingress.agent_automation_facade, "_get_owned_task", return_value=task)
    stage = AsyncMock(return_value=(active, snapshot, 10.0))
    monkeypatch.setattr(automation_ingress.agent_automation_runner, "prepare_manual_run", stage)

    reference = AgentRunReference(run_id=RUN_ID, conversation_id=7)
    start = AsyncMock(return_value=reference)
    monkeypatch.setattr(agent_automation, "start_prepared_run", start)

    async def complete(payload, user_id, tenant_id):
        start.assert_awaited_once_with(snapshot, ACTOR)
        assert payload == AutomationManualCompletion(run_id=42, reference=reference, outcome="project")
        assert (user_id, tenant_id) == ("actor", "tenant")
        return terminal

    project = AsyncMock(side_effect=complete)
    monkeypatch.setattr(automation_ingress.agent_automation_runner, "complete_manual_run", project)
    path = "/api/agent/automations/8/run"
    identity = {"kind": "session", "user_id": ACTOR.user_id, "tenant_id": ACTOR.tenant_id}
    with TestClient(runtime) as client:
        headers = {IDENTITY_HEADER: sign_identity(identity, "runtime", "POST", path, b"")}
        response = client.post(path, headers=headers)
    assert response.status_code == 200
    assert response.headers["X-AgentOS-Run-ID"] == RUN_ID
    assert response.json()["data"] == {key: value for key, value in terminal.items() if key != "projection_message_index"}
    task_lookup.assert_called_once_with(8, "tenant", "actor")
    stage.assert_awaited_once_with(task)
    project.assert_awaited_once()
