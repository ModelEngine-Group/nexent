# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exercise Management capability queries through the signed AgentOS transport."""

import httpx
import pytest
from fastapi import FastAPI

from agentos.errors import RuntimeServiceUnavailableError, RuntimeUpstreamError
from agentos.ingress.automation import CapabilityResolution
from agentos.protocol import BODY_KEY, PRINCIPAL_KEY, AgentOperation
from contracts.constants import environment
from contracts.errors.exceptions import AutomationCapabilityNotReadyError
from infrastructure.agentos_identity import verify_call
from management.services.automation import capabilities as management
from runtime.agentos.routers import automation

OPERATION = AgentOperation.AUTOMATION_CAPABILITIES


@pytest.fixture
def bridge(monkeypatch, mocker):
    app = FastAPI()
    app.include_router(automation.create_automation_router(), prefix="/api")
    resolve = mocker.patch.object(automation, "resolve_agent_capabilities")
    monkeypatch.setattr(environment, "RUNTIME_SERVICE_URL", "http://runtime")
    monkeypatch.setattr(environment, "JWT_SECRET", "signed-automation-capability-test-secret")

    @app.middleware("http")
    async def signed(request, call_next):
        token = request.headers.get("authorization", "").removeprefix("Bearer ")
        if token:
            body = await request.body()
            request.scope[PRINCIPAL_KEY] = verify_call(token, OPERATION, body)
            request.scope[BODY_KEY] = body
        return await call_next(request)

    def connect(**kwargs):
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), **kwargs)

    monkeypatch.setattr(management, "create_httpx_client", connect)
    return resolve, connect


@pytest.mark.asyncio
async def test_signed_query_uses_runtime_actor_version_and_model(bridge):
    resolve, _ = bridge
    resolve.return_value = CapabilityResolution(
        executable=False, agent_snapshot={"agent_id": 7}, missing_capabilities=[{"name": "web_search"}],
    )
    result = await management.resolve_agent_capabilities(7, "tenant", "actor", "search", 3, model_id=102)
    resolve.assert_awaited_once_with(7, "tenant", "actor", "search", version_no=3, model_id=102)
    assert result == resolve.return_value


@pytest.mark.asyncio
async def test_unsigned_query_rejected_before_inspection(bridge):
    resolve, connect = bridge
    async with connect() as client:
        response = await client.post("http://runtime/api" + OPERATION.value, json={})
    assert response.status_code == 401
    resolve.assert_not_awaited()


@pytest.mark.asyncio
async def test_unavailable_bindings_never_trigger_management_compilation(bridge):
    resolve, _ = bridge
    resolve.side_effect = AutomationCapabilityNotReadyError("private resource name")
    with pytest.raises(AutomationCapabilityNotReadyError) as exc:
        await management.resolve_agent_capabilities(7, "tenant", "actor", "search")
    assert "private resource name" not in str(exc.value)


@pytest.mark.asyncio
@pytest.mark.parametrize("status,error", [(200, RuntimeServiceUnavailableError), (503, RuntimeUpstreamError)])
async def test_incomplete_or_failed_response_cannot_admit_task(bridge, monkeypatch, status, error):
    def connect(**kwargs):
        transport = httpx.MockTransport(lambda request: httpx.Response(status, json={}))
        return httpx.AsyncClient(transport=transport, **kwargs)

    monkeypatch.setattr(management, "create_httpx_client", connect)
    with pytest.raises(error):
        await management.resolve_agent_capabilities(7, "tenant", "actor", "search")
