# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from contracts.agentos import AgentStop
from contracts.constants import environment
from gateway.identity.downstream import IDENTITY_HEADER, sign_identity
from gateway.identity.middleware import GatewayIdentityMiddleware
from infrastructure.agentos_client import AgentOSClient
from infrastructure.agentos_identity import ServicePrincipal
from management.api.agent import automation_ingress
from runtime.api import agent_automation

PATH = "/api/agent/automations/runs/42/cancel"
ACTOR = ServicePrincipal("actor", "tenant")
RUN_ID = "a" * 32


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
