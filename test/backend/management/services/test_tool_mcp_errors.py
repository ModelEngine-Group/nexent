# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Regression checks for MCP tool discovery and validation failures."""

import json
from functools import partial
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from mcp.shared.exceptions import McpError
from mcp.types import ErrorData

from contracts.agent.tool import ToolValidateRequest
from contracts.errors.exceptions import MCPConnectionError, ToolExecutionException
from management.services.tool import discovery, validation
from test.backend.configuration.helpers import system_config_snapshot


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["discover", "validate"])
async def test_wrong_mcp_path_is_identified_at_initialize(mocker, operation):
    methods = []

    def wrong_path(request):
        methods.append(json.loads(request.content)["method"])
        return httpx.Response(404, text="private upstream error")

    factory = partial(discovery.create_verified_httpx_client, transport=httpx.MockTransport(wrong_path))
    mocker.patch.object(discovery, "create_verified_httpx_client", new=factory)
    module = discovery if operation == "discover" else validation
    mocker.patch.object(module, "get_config_snapshot", return_value=system_config_snapshot())
    url = "https://tools.invalid/wrong-path"
    if operation == "discover":
        with pytest.raises(MCPConnectionError, match="^MCP endpoint not found$"):
            await discovery.get_tool_from_remote_mcp_server("remote", url)
    else:
        with pytest.raises(ToolExecutionException, match="^MCP endpoint not found$"):
            await validation._call_mcp_tool(url, "lookup", {})

    assert methods == ["initialize"]


@pytest.fixture
def mcp_client(mocker):
    client = MagicMock()
    client.__aenter__.return_value = client
    client.list_tools = AsyncMock()
    client.call_tool = AsyncMock()
    config = system_config_snapshot(MCP_REQUEST_TIMEOUT_SECONDS=5, RUNTIME_MCP_TOOL_TIMEOUT_SECONDS=10)
    for module in (discovery, validation):
        mocker.patch.object(module, "get_config_snapshot", return_value=config)
        mocker.patch.object(module, "Client", return_value=client)
    return client


@pytest.mark.asyncio
@pytest.mark.parametrize(("failure", "expected"), [
    pytest.param(httpx.ReadTimeout("private header"), "MCP connection timeout", id="timeout"),
    pytest.param(ExceptionGroup("task group", [ConnectionRefusedError("private host")]),
                 "MCP connection refused", id="refused"),
    pytest.param(RuntimeError("private details"), "MCP connection failed", id="unknown"),
])
async def test_discovery_only_returns_safe_connection_reasons(mcp_client, failure, expected, caplog):
    mcp_client.list_tools.side_effect = failure

    with pytest.raises(MCPConnectionError) as caught:
        await discovery.get_tool_from_remote_mcp_server("remote", "https://tools.invalid/mcp")

    assert str(caught.value) == expected
    assert caught.value.__cause__ is failure
    assert "private" not in caplog.text
    mcp_client.__aexit__.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize(("failure", "expected"), [
    pytest.param(TimeoutError(), "MCP connection timeout", id="timeout"),
    pytest.param(httpx.InvalidURL("private URL"), "MCP invalid address", id="address"),
    pytest.param(RuntimeError("private details"), "MCP connection failed", id="unknown"),
])
async def test_remote_tool_validation_preserves_error_type_and_skips_call_on_handshake_failure(
    mocker, mcp_client, failure, expected, caplog,
):
    mocker.patch.object(validation, "get_mcp_server_by_name_and_tenant", return_value="https://tools.invalid/mcp")
    mocker.patch.object(validation, "get_mcp_authorization_token_by_name_and_url", return_value="private token")
    mocker.patch.object(validation, "get_mcp_custom_headers_by_name_and_url", return_value={})
    mcp_client.__aenter__.side_effect = failure
    request = ToolValidateRequest(name="lookup", source="mcp", usage="remote")

    with pytest.raises(ToolExecutionException) as caught:
        await validation.validate_tool_impl(request, tenant_id="tenant", user_id="user")

    assert str(caught.value) == expected
    assert "private" not in caplog.text
    mcp_client.call_tool.assert_not_awaited()


@pytest.mark.asyncio
async def test_invalid_transport_address_is_reported_before_opening_client(mcp_client):
    with pytest.raises(ToolExecutionException, match="^MCP invalid address$"):
        await validation._call_mcp_tool("not-a-url", "lookup", {})

    mcp_client.__aenter__.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [
    pytest.param(McpError(ErrorData(code=408, message="private provider text")), id="mcp-deadline"),
    pytest.param(httpx.ReadTimeout("private provider text"), id="http-deadline"),
])
async def test_tool_transport_timeout_is_distinct_from_handshake_failure(mcp_client, failure):
    mcp_client.call_tool.side_effect = failure

    with pytest.raises(ToolExecutionException, match="^MCP tool execution timed out$") as caught:
        await validation._call_mcp_tool("https://tools.invalid/mcp", "lookup", {})

    assert caught.value.__cause__ is failure
    mcp_client.__aexit__.assert_awaited_once()


@pytest.mark.asyncio
async def test_tool_error_after_handshake_is_not_a_connection_failure(mcp_client):
    failure = McpError(ErrorData(code=-32602, message="invalid timeout argument"))
    mcp_client.call_tool.side_effect = failure

    with pytest.raises(McpError) as caught:
        await validation._call_mcp_tool("https://tools.invalid/mcp", "lookup", {})

    assert caught.value is failure
    mcp_client.__aexit__.assert_awaited_once()
