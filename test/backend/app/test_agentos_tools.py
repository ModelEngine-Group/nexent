# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Tool calling stays in Runtime with bounded request ownership and typed transport."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from agentos.protocol import AgentToolInvocation, AgentToolResult, ToolBinding
from contracts.constants import environment
from fastapi import FastAPI
from runtime.agentos.routers import tools
from runtime.agentos.middleware import AgentOSMiddleware

from web.agentos_client import AgentOSClient


def payload(tool_id="analyze_text_file"):
    return AgentToolInvocation(
        run_id="a" * 32,
        tool=ToolBinding(tool_id=tool_id, version="1"),
        inputs={
            "file_url_list": ["https://sensitive.invalid/private"],
            "query": "private query",
        },
    )


@pytest.mark.asyncio
async def test_knowledge_trial_accepts_only_query_inputs_and_releases_scope(mocker):
    from agentos.errors import RuntimeUpstreamError

    mocker.patch.object(environment, "JWT_SECRET", "synthetic-tool-test")
    manager = MagicMock()
    scopes = []

    async def run(lane, spec, action, request, actor, scope):
        scopes.append(scope)
        assert request.tool.version == "2" and actor.tenant_id == "tenant-a"
        return AgentToolResult(result="found")

    manager.run = AsyncMock(side_effect=run)
    app = FastAPI(root_path="/api")
    app.add_middleware(AgentOSMiddleware)
    app.include_router(tools.create_tool_router(manager))
    api = AgentOSClient("http://runtime", lambda **kwargs: httpx.AsyncClient(transport=httpx.ASGITransport(app), **kwargs))
    request = AgentToolInvocation(run_id="a" * 32, tool=ToolBinding(tool_id="knowledge_base_search", version="2"),
                                  inputs={"query": "question"})
    assert (await api.invoke_tool(request, "user-a", "tenant-a")).result == "found"
    assert scopes[0].cancelled
    request.inputs["file_ids"] = ["f" * 32]
    with pytest.raises(RuntimeUpstreamError) as error:
        await api.invoke_tool(request, "user-a", "tenant-a")
    assert error.value.status_code == 422 and manager.run.await_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["success", "unsupported", "timeout", "analyze_image", "analyze_audio", "analyze_video"])
async def test_tool_router_scope_deadline_and_allowed_binding(mocker, caplog, mode):
    mocker.patch.object(environment, "JWT_SECRET", "synthetic-tool-test")
    manager = MagicMock()
    seen = []

    async def run(lane, spec, action, request, actor, scope):
        seen.append(scope)
        assert (
            lane == "model-tool-io"
            and spec.run_id == "a" * 32
            and callable(spec.close_hook)
        )
        if mode == "timeout":
            await asyncio.Future()
        return AgentToolResult(result=["analysis"])

    manager.run = AsyncMock(side_effect=run)
    mocker.patch.object(tools, "TOOL_INVOCATION_SECONDS", 0.02)
    app = FastAPI(root_path="/api")
    app.add_middleware(AgentOSMiddleware)
    app.include_router(tools.create_tool_router(manager))
    api = AgentOSClient(
        "http://runtime",
        lambda **kwargs: httpx.AsyncClient(
            transport=httpx.ASGITransport(app), **kwargs
        ),
    )
    if mode not in {"unsupported", "timeout"}:
        trial = payload() if mode == "success" else payload(mode)
        assert (await api.invoke_tool(trial, "user-a", "tenant-a")).result == [
            "analysis"
        ]
    else:
        from agentos.errors import RuntimeUpstreamError

        with pytest.raises(RuntimeUpstreamError) as error:
            await api.invoke_tool(
                payload(
                    "unknown_tool" if mode == "unsupported" else "analyze_text_file"
                ),
                "user-a",
                "tenant-a",
            )
        assert error.value.status_code == (422 if mode == "unsupported" else 504)
    if mode == "unsupported":
        manager.run.assert_not_called()
    else:
        assert seen[0].cancelled
    assert "private query" not in caplog.text and "sensitive.invalid" not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("name, slot", [
    ("analyze_text_file", "llm"), ("analyze_image", "vlm"),
    ("analyze_audio", "vlm4"), ("analyze_video", "vlm3"),
])
async def test_management_compiles_trial_and_uses_agentos_only(mocker, name, slot):
    from contracts.agent.tool import ToolValidateRequest
    from tools.snapshot import analysis as agent_preparation_analysis
    from management.services.tool import analysis_validation, validation

    lookup = mocker.patch.object(
        agent_preparation_analysis, "get_model_by_model_id",
        return_value={"model_id": 9, "model_type": slot, "update_time": "v1"},
    )
    client = SimpleNamespace(
        invoke_tool=AsyncMock(return_value=AgentToolResult(result=["analysis"]))
    )
    mocker.patch.object(analysis_validation, "AgentOSClient", return_value=client)

    async def blocking(name, action, *args, **kwargs):
        return action(*args)

    mocker.patch.object(analysis_validation, "run_blocking", side_effect=blocking)
    request = ToolValidateRequest(
        name=name, source="local", params={"selected_model_id": 9},
        inputs={"query": "hello"},
    )
    local = mocker.patch.object(validation, "_validate_local_tool")
    assert await validation.validate_tool_impl(request, "tenant-a", "user-a") == ["analysis"]
    local.assert_not_called()
    actual, user_id, tenant_id = client.invoke_tool.call_args.args
    lookup.assert_called_once_with(9, "tenant-a")
    assert (actual.tool.tool_id, actual.tool.version) == (name, "1")
    assert actual.tool.parameters["model"] == {"model_id": 9, "revision": "v1"}
    assert actual.inputs == request.inputs
    assert len(actual.run_id) == 32 and (user_id, tenant_id) == ("user-a", "tenant-a")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("tenant", "user"), [(None, "user"), ("tenant", None), (None, None)]
)
async def test_trial_rejects_missing_identity_before_compilation(mocker, tenant, user):
    from contracts.errors.exceptions import ToolExecutionException
    from management.services.tool import analysis_validation

    compiler = mocker.patch.object(analysis_validation, "_binding")
    with pytest.raises(ToolExecutionException):
        await analysis_validation.validate_analysis_tool(SimpleNamespace(), tenant, user)
    compiler.assert_not_called()


@pytest.mark.parametrize("name, key", [
    ("analyze_text_file", "llm_model"), ("analyze_image", "vlm_model"),
])
def test_runtime_owns_tool_monitoring_and_cancellation_scope(mocker, name, key):
    from nexent.core.concurrency import RunCancellationScope

    from agentos.identity import ServicePrincipal

    actor, scope = ServicePrincipal("user-a", "tenant-a"), RunCancellationScope()
    config = SimpleNamespace(
        metadata={key: SimpleNamespace(display_name="long-model")}
    )
    materialize = mocker.patch.object(
        tools, "materialize_analysis_tools", return_value={name: config}
    )
    tool = SimpleNamespace(forward=MagicMock(return_value=["analysis"]))
    mocker.patch.object(tools.ToolResources, "create_local_tool", return_value=tool)
    monitor = mocker.patch.object(tools, "set_monitoring_context")
    operation = mocker.patch.object(tools, "set_monitoring_operation")
    request = payload(name)
    assert tools.execute_tool(request, actor, scope).result == ["analysis"]
    materialize.assert_called_once_with(
        [request.tool], actor, run_id=request.run_id, cancellation_scope=scope
    )
    monitor.assert_called_once_with(tenant_id="tenant-a")
    operation.assert_called_once_with("tool_validation", display_name="long-model")


def test_internal_capabilities_are_not_exposed_as_tool_configuration(mocker):
    from tools.local import catalog
    from nexent.core.tools.analyze_text_file_tool import AnalyzeTextFileTool

    mocker.patch.object(
        catalog, "get_local_tools_classes", return_value=[AnalyzeTextFileTool]
    )
    params = catalog.get_local_tools_description_zh()["analyze_text_file"]["params"]
    assert [parameter["name"] for parameter in params] == ["selected_model_id"]


@pytest.mark.asyncio
async def test_tool_client_total_deadline_closes_transport_once(mocker, caplog):
    from agentos.errors import RuntimeServiceTimeoutError

    from agentos import client as agentos_client

    mocker.patch.object(environment, "JWT_SECRET", "synthetic-tool-deadline")
    mocker.patch.object(agentos_client, "_TOOL_DEADLINE_SECONDS", 0.02)

    class Transport(httpx.AsyncBaseTransport):
        calls = closes = 0
        exited = False

        async def handle_async_request(self, request):
            self.calls += 1
            try:
                await asyncio.Future()
            finally:
                self.exited = True

        async def aclose(self):
            self.closes += 1

    transport = Transport()
    client = AgentOSClient(
        "http://runtime",
        lambda **kwargs: httpx.AsyncClient(transport=transport, **kwargs),
    )
    with pytest.raises(RuntimeServiceTimeoutError):
        await client.invoke_tool(payload(), "user-a", "tenant-a")
    assert transport.exited
    assert transport.calls == transport.closes == 1
    assert "agentos_tool_timeout" in caplog.text and "private query" not in caplog.text
