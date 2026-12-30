# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Safe connection diagnostics shared by remote MCP operations."""

import json
import socket
from functools import partial
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from contracts.errors.exceptions import MCPConnectionError
from management.services.mcp import health, service
from management.services.mcp.errors import streamable_client_factory
from test.backend.configuration.helpers import system_config_snapshot


def _status_error(status):
    request = httpx.Request("POST", "https://timeout.invalid:4040/mcp?key=private")
    response = httpx.Response(status, request=request)
    with pytest.raises(httpx.HTTPStatusError) as caught:
        response.raise_for_status()
    return caught.value


@pytest.mark.parametrize(("failure", "expected"), [
    (httpx.InvalidURL("invalid port"), "MCP invalid address"),
    (ValueError("Invalid HTTP/S URL provided for SSE."), "MCP invalid address"),
    (socket.gaierror("Name or service not known"), "MCP address unreachable"),
    (httpx.ConnectError("All connection attempts failed"), "MCP address unreachable"),
    (ExceptionGroup("task group", [ExceptionGroup("inner", [httpx.ReadTimeout("")])]), "MCP connection timeout"),
    (_status_error(401), "MCP authentication failed"),
    (_status_error(404), "MCP endpoint not found"),
    (_status_error(405), "MCP protocol or endpoint invalid"),
    (_status_error(504), "MCP connection timeout"),
    (_status_error(500), "MCP connection failed"),
    (RuntimeError("unknown https://example.invalid:4040/timeout?key=private"), "MCP connection failed"),
])
def test_classify_without_copying_private_data(failure, expected):
    assert health._format_mcp_connection_error(failure) == expected


def test_root_cause_wins_over_generic_transport_wrapper_and_cycles_terminate():
    wrapper = httpx.ConnectError("All connection attempts failed")
    wrapper.__cause__ = ConnectionRefusedError()
    wrapper.__cause__.__context__ = wrapper
    assert health._format_mcp_connection_error(wrapper) == "MCP connection refused"
    wrapper.__cause__ = wrapper
    assert health._format_mcp_connection_error(wrapper) == "MCP address unreachable"


@pytest.mark.asyncio
@pytest.mark.parametrize("probe", [health.test_mcp_connection, health.mcp_server_health])
async def test_handshake_timeout_is_distinct_from_bad_address(mocker, probe):
    client = MagicMock()
    wrapper = RuntimeError("Failed to initialize server session")
    wrapper.__cause__ = TimeoutError()
    client.__aenter__.side_effect = wrapper
    mocker.patch.object(health, "Client", return_value=client)
    mocker.patch.object(health, "get_config_snapshot", return_value=system_config_snapshot())
    with pytest.raises(MCPConnectionError, match="^MCP invalid address$"):
        await probe("not-a-url")
    with pytest.raises(MCPConnectionError, match="^MCP connection timeout$"):
        await probe("https://example.invalid/mcp")
    client.__aenter__.assert_awaited_once()
    client.list_tools.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(("status", "expected"), [
    (404, "MCP endpoint not found"),
    (200, "MCP protocol or endpoint invalid"),
])
async def test_initialization_at_non_mcp_path_is_not_a_timeout(mocker, status, expected):
    requests = []

    def wrong_path(request):
        requests.append(json.loads(request.content)["method"])
        return httpx.Response(status, headers={"Content-Type": "text/html"}, text="<html>private</html>")

    factory = partial(health.create_verified_httpx_client, transport=httpx.MockTransport(wrong_path))
    mocker.patch.object(health, "create_verified_httpx_client", new=factory)
    config = system_config_snapshot(MCP_REQUEST_TIMEOUT_SECONDS=2)
    mocker.patch.object(health, "get_config_snapshot", return_value=config)
    with pytest.raises(MCPConnectionError) as caught:
        await health.test_mcp_connection("https://example.invalid/wrong-path")
    assert str(caught.value) == expected
    assert requests == ["initialize"]


@pytest.mark.asyncio
@pytest.mark.parametrize(("method", "status"), [("tools/list", 404), ("notifications/initialized", 200)])
async def test_response_check_is_limited_to_initialization(method, status):
    transport = httpx.MockTransport(lambda request: httpx.Response(status))
    factory = streamable_client_factory(health.create_verified_httpx_client)
    async with factory(transport=transport) as client:
        response = await client.post("https://example.invalid/mcp", json={"method": method})
    assert response.status_code == status


@pytest.mark.asyncio
async def test_container_retries_keep_last_reason_and_release_failed_container(mocker):
    record = {"container_port": 8080, "config_json": {"mcpServers": {"s": {"command": "echo"}}}}
    mocker.patch.object(service, "require_mcp_edit", return_value=record)
    mocker.patch.object(service, "check_runtime_host_port_available", return_value=True)
    manager = mocker.patch.object(service, "MCPContainerManager").return_value
    manager.start_mcp_container = AsyncMock(return_value={"container_id": "new", "mcp_url": "http://host/mcp"})
    manager.stop_mcp_container = AsyncMock()
    mocker.patch.object(service.asyncio, "sleep", new=AsyncMock())
    mocker.patch.object(service, "mcp_server_health", new=AsyncMock(side_effect=[
        *[MCPConnectionError("MCP connection refused") for _ in range(9)],
        MCPConnectionError("MCP connection timeout"),
    ]))
    fields = mocker.patch.object(service, "update_mcp_record_container_fields_by_id")
    enabled = mocker.patch.object(service, "update_mcp_record_enabled_by_id")

    with pytest.raises(MCPConnectionError, match="^MCP connection timeout$"):
        await service.update_mcp_service_enabled(tenant_id="tenant", user_id="user", mcp_id=1, enabled=True)

    manager.stop_mcp_container.assert_awaited_once_with("new")
    assert fields.call_args.kwargs["container_id"] is None
    assert fields.call_args.kwargs["status"] is False
    enabled.assert_not_called()
