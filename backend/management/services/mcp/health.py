# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import asyncio
from contextlib import AsyncExitStack, asynccontextmanager

from fastmcp import Client
from fastmcp.client.transports import SSETransport, StreamableHttpTransport

from contracts.errors.exceptions import MCPConnectionError, McpNotFoundError, McpValidationError
from infrastructure.system_configuration.runtime import get_config_snapshot
from management.db.mcp.remote import (
    get_mcp_authorization_token_by_name_and_url,
    get_mcp_custom_headers_by_name_and_url,
    get_mcp_record_by_id_and_tenant,
    get_mcp_ssl_verify_by_name_and_url,
    update_mcp_record_status_by_id,
    update_mcp_status_by_name_and_url,
)
from management.services.mcp.common import logger
from management.services.mcp.errors import format_mcp_connection_error as _format_mcp_connection_error
from management.services.mcp.errors import streamable_client_factory
from web.client import create_httpx_client, create_verified_httpx_client


async def mcp_server_health(
    remote_mcp_server: str,
    authorization_token: str | None = None,
    custom_headers: dict | None = None,
    ssl_verify: bool = True,
) -> bool:
    """Check if an MCP server is healthy and reachable via MCP protocol.

    Returns True if the server is reachable and responds to tool listing.
    Raises MCPConnectionError if the server is unreachable or does not support MCP.
    """
    url_stripped = remote_mcp_server.strip()
    headers = {}
    if authorization_token:
        headers["Authorization"] = authorization_token
    if custom_headers:
        headers.update(custom_headers)

    tool_names = await _mcp_protocol_health_check(url_stripped, headers, ssl_verify=ssl_verify)
    if not tool_names:
        raise MCPConnectionError(
            "MCP server is unreachable or does not support MCP protocol"
        )
    return True


def _select_mcp_httpx_client_factory(ssl_verify: bool):
    """Pick the httpx client factory matching the record's TLS verification flag."""
    return create_verified_httpx_client if ssl_verify else create_httpx_client


@asynccontextmanager
async def _mcp_session(url: str, headers: dict, ssl_verify: bool):
    """Apply the same transport, handshake deadline and safe errors to both probes."""
    try:
        factory = _select_mcp_httpx_client_factory(ssl_verify)
        if url.endswith("/sse"):
            transport = SSETransport(url=url, headers=headers, httpx_client_factory=factory)
        else:
            transport = StreamableHttpTransport(
                url=url, headers=headers, httpx_client_factory=streamable_client_factory(factory)
            )
        timeout = get_config_snapshot().get("MCP_REQUEST_TIMEOUT_SECONDS")
        client = Client(transport=transport)
        async with AsyncExitStack() as stack:
            await asyncio.wait_for(stack.enter_async_context(client), timeout=timeout)
            yield client
    except Exception as exc:
        raise MCPConnectionError(_format_mcp_connection_error(exc)) from exc


async def _mcp_protocol_health_check(url_stripped: str, headers: dict, ssl_verify: bool = True) -> list[str]:
    """Verify that the initialized service can list tools with the supplied credentials."""
    async with _mcp_session(url_stripped, headers, ssl_verify) as client:
        tools = await client.list_tools()
        return [tool.name for tool in tools] if tools else []


async def _mcp_protocol_connect(url_stripped: str, headers: dict, ssl_verify: bool = True) -> bool:
    """Test only initialization, propagating a safe reason when the handshake fails."""
    async with _mcp_session(url_stripped, headers, ssl_verify) as client:
        return client.is_connected()


async def test_mcp_connection(
    server_url: str,
    authorization_token: str | None = None,
    custom_headers: dict | None = None,
    ssl_verify: bool = True,
) -> bool:
    """Test connectivity to an MCP server using a lightweight initialize handshake.

    Return the connection state or raise MCPConnectionError on handshake failure.
    Does NOT call list_tools(), making it faster and lighter than
    mcp_server_health().
    """
    url_stripped = server_url.strip()
    headers = {}
    if authorization_token:
        headers["Authorization"] = authorization_token
    if custom_headers:
        headers.update(custom_headers)

    return await _mcp_protocol_connect(url_stripped, headers, ssl_verify=ssl_verify)


async def check_mcp_health_and_update_db(
    mcp_url, service_name, tenant_id, user_id
) -> None:
    """Check MCP health and update database status.

    Args:
        mcp_url: MCP server URL
        service_name: MCP service name
        tenant_id: Tenant ID
        user_id: User ID

    Raises:
        MCPConnectionError: If MCP connection fails
    """
    authorization_token = get_mcp_authorization_token_by_name_and_url(
        mcp_name=service_name, mcp_server=mcp_url, tenant_id=tenant_id
    )
    custom_headers = get_mcp_custom_headers_by_name_and_url(
        mcp_name=service_name, mcp_server=mcp_url, tenant_id=tenant_id
    )
    ssl_verify = get_mcp_ssl_verify_by_name_and_url(
        mcp_name=service_name, mcp_server=mcp_url, tenant_id=tenant_id
    )

    failure = None
    try:
        status = await mcp_server_health(
            remote_mcp_server=mcp_url,
            authorization_token=authorization_token,
            custom_headers=custom_headers,
            ssl_verify=ssl_verify,
        )
    except Exception as exc:
        status = False
        failure = MCPConnectionError(_format_mcp_connection_error(exc))

    update_mcp_status_by_name_and_url(
        mcp_name=service_name,
        mcp_server=mcp_url,
        tenant_id=tenant_id,
        user_id=user_id,
        status=status,
    )
    if not status:
        raise failure or MCPConnectionError("MCP connection failed")


async def check_mcp_service_health(
    *,
    tenant_id: str,
    user_id: str,
    mcp_id: int,
    persist_status: bool = True,
) -> str:
    """Check MCP service health by ID.

    Args:
        tenant_id: Tenant ID
        user_id: User ID
        mcp_id: MCP record ID

    Returns:
        "healthy" if MCP is reachable

    Raises:
        McpNotFoundError: If MCP record is not found
        McpValidationError: If MCP server URL is empty
        MCPConnectionError: If MCP connection fails
    """
    record = get_mcp_record_by_id_and_tenant(mcp_id=mcp_id, tenant_id=tenant_id)
    if not record:
        raise McpNotFoundError("MCP record not found")

    server_url = record.get("mcp_server")
    if not server_url:
        raise McpValidationError("MCP server URL is empty")

    # API-type MCPs are plain HTTP APIs described by OpenAPI JSON and have no
    # MCP protocol endpoint, so skip the MCP protocol handshake and treat them
    # as healthy (consistent with the enable/disable path).
    config_json = record.get("config_json")
    if isinstance(config_json, dict) and "openapi" in config_json:
        if persist_status:
            update_mcp_record_status_by_id(
                mcp_id=mcp_id,
                tenant_id=tenant_id,
                user_id=user_id,
                status=True,
            )
        return "healthy"

    authorization_token = record.get("authorization_token")
    custom_headers = record.get("custom_headers")
    ssl_verify = record.get("ssl_verify", True)

    try:
        status = await mcp_server_health(
            remote_mcp_server=server_url,
            authorization_token=authorization_token,
            custom_headers=custom_headers,
            ssl_verify=ssl_verify,
        )
    except MCPConnectionError:
        if persist_status:
            update_mcp_record_status_by_id(
                mcp_id=mcp_id,
                tenant_id=tenant_id,
                user_id=user_id,
                status=False,
            )
        raise
    except Exception as exc:
        logger.error("MCP health check failed (%s)", type(exc).__name__)
        if persist_status:
            update_mcp_record_status_by_id(
                mcp_id=mcp_id,
                tenant_id=tenant_id,
                user_id=user_id,
                status=False,
            )
        raise MCPConnectionError(_format_mcp_connection_error(exc)) from exc

    if persist_status:
        update_mcp_record_status_by_id(
            mcp_id=mcp_id,
            tenant_id=tenant_id,
            user_id=user_id,
            status=status,
        )

    if not status:
        raise MCPConnectionError("MCP connection failed")

    return "healthy"
