# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Preserve input and error contracts at the public Management run boundary."""

import httpx
import pytest
from starlette.responses import StreamingResponse

from web.server.app_factory import create_app
from contracts.errors.exceptions import (
    AgentNotFoundError, ForbiddenError, ModelNotConfiguredError, RunModelControlsError,
    SnapshotCompilationError, UnauthorizedError, UnknownMCPArgumentOverrideError, ValidationError,
)
from management.api.agent import conversation_run
from management.services.agent.runtime import client as runtime_client
from management.services.agent.preparation import evaluation_snapshot


@pytest.fixture
async def public_client(mocker, request):
    identity = mocker.patch.object(conversation_run, "get_current_user_id", return_value=("actor", "tenant"))
    app = create_app(enable_monitoring=False)
    app.include_router(conversation_run.router)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=getattr(request, "param", False)),
        base_url="http://management",
    ) as client:
        yield client, identity


@pytest.mark.asyncio
@pytest.mark.parametrize("public_client", [True], indirect=True)
async def test_missing_agent_is_handled_without_an_asgi_server_error(public_client, mocker):
    client, _ = public_client
    mocker.patch.object(conversation_run, "forward_conversation_run", side_effect=AgentNotFoundError("absent"))

    for _ in range(2):
        response = await client.post(
            "/api/agent/run", json={"query": "hello", "agent_id": 7, "is_debug": True},
            headers={"x-request-id": "absent-agent"},
        )
        assert response.status_code == 404
        assert response.json() == {
            "code": "NOT_FOUND", "message": "Resource not found", "status": 404, "requestId": "absent-agent",
        }
        assert "conversation_id" not in response.headers


@pytest.mark.asyncio
async def test_unknown_bound_mcp_override_is_a_bad_request(public_client, mocker):
    client, _ = public_client
    cause = UnknownMCPArgumentOverrideError("Unknown MCP argument override")

    async def compile_bad_binding(*_args, **_kwargs):
        raise SnapshotCompilationError("resource", cause) from cause

    mocker.patch.object(conversation_run, "forward_conversation_run", side_effect=compile_bad_binding)
    response = await client.post("/api/agent/run", json={"query": "hello", "agent_id": 7, "is_debug": True})
    assert response.status_code == 400
    assert response.json() == {"message": "Unknown MCP argument override"}


@pytest.mark.asyncio
async def test_plain_value_error_cause_surfaces_as_snapshot_conflict(public_client, mocker):
    client, _ = public_client

    async def fail_preparation(*_args, **_kwargs):
        # The public mapping classifies causes by type, even if their messages
        # match: a plain ValueError never hits the override branch (400) but,
        # as a configuration-class cause, surfaces as the actionable 409.
        cause = ValueError("Unknown MCP argument override")
        raise SnapshotCompilationError("resource", cause) from cause

    prepare = mocker.patch.object(evaluation_snapshot, "prepare_debug_snapshot", side_effect=fail_preparation)
    transport = mocker.patch.object(runtime_client, "_agentos_client").return_value

    response = await client.post("/api/agent/run", json={"query": "hello", "agent_id": 7, "is_debug": True})

    assert response.status_code == 409
    body = response.json()
    assert body["code"] == "030106"
    assert body["details"] == {"stage": "resource", "category": "contract", "cause": "ValueError"}
    assert "conversation_id" not in response.headers
    prepare.assert_awaited_once()
    assert transport.mock_calls == []


@pytest.mark.asyncio
async def test_debug_request_preserves_identity_locale_and_time_zone(public_client, mocker):
    client, identity = public_client
    mocker.patch.object(
        conversation_run, "forward_conversation_run",
        return_value=StreamingResponse(iter([b"data: answer\n\n"])),
    )
    request = {"query": "hello", "agent_id": 7, "version_no": 2, "is_debug": True, "model_id": 11}

    response = await client.post("/api/agent/run", json=request, headers={
        "Authorization": "Bearer session", "Cookie": "NEXT_LOCALE=en", "X-User-Timezone": "Asia/Shanghai",
    })

    assert response.status_code == 200
    assert response.content == b"data: answer\n\n"
    identity.assert_called_once_with("Bearer session")
    payload, user, tenant = conversation_run.forward_conversation_run.await_args.args
    assert (user, tenant, payload.language, payload.timezone) == ("actor", "tenant", "en", "Asia/Shanghai")
    assert payload.request == request


@pytest.mark.asyncio
async def test_unsupported_debug_returns_422_without_starting_runtime(public_client, mocker):
    client, _ = public_client
    prepare = mocker.patch.object(evaluation_snapshot, "prepare_debug_snapshot", return_value=None)
    transport = mocker.patch.object(runtime_client, "_agentos_client").return_value

    response = await client.post("/api/agent/run", json={"query": "hello", "agent_id": 7, "is_debug": True})

    assert response.status_code == 422
    assert response.json() == {"message": "Agent resources could not be prepared for AgentOS"}
    prepare.assert_awaited_once()
    assert transport.mock_calls == []


@pytest.mark.asyncio
async def test_debug_preserves_failing_child_context(public_client, mocker):
    client, _ = public_client
    mocker.patch.object(evaluation_snapshot, "prepare_debug_snapshot", side_effect=RunModelControlsError(
        "model_not_available", agent_id=48, agent_name="厨师助手", version_no=1,
    ))
    transport = mocker.patch.object(runtime_client, "_agentos_client").return_value
    response = await client.post("/api/agent/run", json={"query": "hello", "agent_id": 7, "is_debug": True})
    assert response.status_code == 404
    assert response.json() == {"message": {"code": "model_not_available", "details": {
        "agent_id": 48, "agent_name": "厨师助手", "version_no": 1,
    }}}
    assert transport.mock_calls == []


@pytest.mark.asyncio
async def test_deleted_analysis_model_returns_actionable_error(public_client, mocker):
    from tools.snapshot.analysis import prepare_analysis_tool
    from tools.snapshot import analysis as agent_preparation_analysis
    from nexent.core.agents.contracts.config import ToolConfig

    client, _ = public_client
    lookup = mocker.patch.object(agent_preparation_analysis, "get_model_by_model_id", return_value=None)

    async def prepare_run(*args, metrics_started_ns):
        assert metrics_started_ns > 0
        tool = ToolConfig(
            name="analyze_image", class_name="AnalyzeImageTool", params={"selected_model_id": "37"},
        )
        prepare_analysis_tool(tool, "tenant")

    mocker.patch.object(conversation_run, "forward_conversation_run", side_effect=prepare_run)

    response = await client.post("/api/agent/run", json={"query": "hello", "agent_id": 7, "conversation_id": 9})

    assert response.status_code == 404
    assert response.json() == {"message": {"code": "analysis_model_not_available"}}
    lookup.assert_called_once_with(37, "tenant")


@pytest.mark.asyncio
@pytest.mark.parametrize("failure,status,detail", [
    (UnauthorizedError("private identity"), 401, "Unauthorized"),
    (ForbiddenError("Access denied"), 403, "Access denied"),
    (ModelNotConfiguredError(), 403, "The selected model is not configured for this Agent"),
    (ValidationError("Invalid input"), 422, "Invalid input"),
    (RunModelControlsError("model_not_available"), 404, {"code": "model_not_available"}),
    (RunModelControlsError("model_not_available", agent_id=48, agent_name="厨师助手", version_no=1),
     404, {"code": "model_not_available", "details": {"agent_id": 48, "agent_name": "厨师助手", "version_no": 1}}),
    (RunModelControlsError("model_unavailable"), 409, {"code": "model_unavailable"}),
    (RunModelControlsError("model_type_invalid"), 400, {"code": "model_type_invalid"}),
    (RuntimeError("private failure"), 500, "Internal server error, please try again later."),
])
async def test_preparation_failure_maps_to_the_public_error_contract(public_client, mocker, failure, status, detail):
    client, _ = public_client
    mocker.patch.object(conversation_run, "forward_conversation_run", side_effect=failure)

    response = await client.post("/api/agent/run", json={"query": "hello", "agent_id": 7})

    assert response.status_code == status
    assert response.json() == {"message": detail}
