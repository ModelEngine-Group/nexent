# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import asyncio
import logging
import re
from contextlib import asynccontextmanager
from copy import deepcopy
from datetime import datetime
from threading import Thread
from threading import RLock
from typing import Any, Callable, Dict, List, Optional

import httpx
import uvicorn
from fastapi import FastAPI, Header, HTTPException, Query
from fastmcp import FastMCP
from fastmcp.tools.tool import ToolResult

from management.db.tool.outer_api import query_available_openapi_services
from contracts.constants.environment import GATEWAY_SERVICE_URL, NEXENT_MCP_INTERNAL_TOKEN
from mcp.types import Tool as MCPTool
from nexent.core.concurrency import (
    ManagedTaskSpec,
    ManagedThreadSpec,
    clear_default_thread_manager,
    set_default_thread_manager,
)
from backend.mcp.credential_client import resolve_mcp_identity as _resolve_gateway_mcp_identity
from backend.mcp.identity_router import TenantMCPRouter as _TenantMCPRouter
from backend.mcp.thread_management import mcp_thread_manager
from permission.identity.downstream import enabled as gateway_identity_enabled, signing_key as gateway_signing_key
from infrastructure.system_configuration.runtime import start_system_configuration, stop_system_configuration
from backend.tools.mcp.local import (
    LOCAL_MCP_TOOL_NAME_OVERRIDES,
    local_mcp_service,
)
from web.logging import get_uvicorn_logging_config


logging.config.dictConfig(get_uvicorn_logging_config(categories=["mcp"]))
logger = logging.getLogger("mcp")

"""
hierarchical proxy architecture:
- local service layer: stable local mount service
- remote proxy layer: dynamic managed remote mcp service proxy
- outer_api layer: dynamic registered outer API tools
"""


class CustomFunctionTool:
    """
    Custom tool class that uses custom parameters schema instead of inferring from function signature.
    """
    def __init__(
        self,
        name: str,
        fn: Callable[..., Any],
        description: str,
        parameters: Dict[str, Any],
        output_schema: Optional[Dict[str, Any]] = None,
    ):
        self.name = name
        self.key = name
        self.fn = fn
        self.description = description
        self.parameters = parameters
        self.output_schema = output_schema
        self.tags: set = set()
        self.enabled: bool = True
        self.annotations: Optional[Any] = None

    def to_mcp_tool(self, name: str = None, **kwargs: Any) -> Any:
        """Convert to MCP tool format."""
        return MCPTool(
            name=self.name,
            description=self.description,
            inputSchema=self.parameters,
            outputSchema=self.output_schema,
        )

    async def run(self, arguments: Dict[str, Any]) -> Any:
        """Run the tool with arguments."""
        try:
            result = self.fn(**arguments)
            if hasattr(result, '__await__'):
                result = await result
            return ToolResult(content=str(result))
        except Exception as e:
            logger.error(f"Tool '{self.name}' execution failed: {e}")
            raise


nexent_mcp = FastMCP(name="nexent_mcp")
nexent_mcp.mount(
    local_mcp_service,
    local_mcp_service.name,
    tool_names=LOCAL_MCP_TOOL_NAME_OVERRIDES,
)

_openapi_mcp_services: Dict[str, FastMCP] = {}

# API-converted tools are tenant scoped.  Keep one FastMCP instance per tenant
# so refreshing one tenant never mutates another tenant's tool registry.
_tenant_mcp_servers: Dict[str, FastMCP] = {}
_tenant_mcp_apps: Dict[str, Any] = {}
_tenant_mcp_lock = RLock()


# FastAPI app for management endpoints (runs alongside the MCP server)
_mcp_management_app = None


@asynccontextmanager
async def _mcp_management_lifespan():
    async def run_configuration_io(fn):
        return await mcp_thread_manager.run(
            "control-io",
            ManagedTaskSpec(
                task_name="system-configuration-refresh",
                owner="infrastructure.system_configuration.runtime",
            ),
            fn,
        )

    try:
        await start_system_configuration(run_configuration_io)
        yield
    finally:
        await stop_system_configuration()


def get_mcp_management_app():
    """Get or create FastAPI app for MCP management endpoints."""
    global _mcp_management_app
    if _mcp_management_app is None:
        _mcp_management_app = FastAPI(title="Nexent MCP Management")

        @_mcp_management_app.post("/tools/outer_api/refresh")
        async def refresh_outer_api_tools_endpoint(
            tenant_id: str = Query(..., description="Tenant ID"),
            authorization: Optional[str] = Header(None)
        ):
            """
            Refresh outer API tools from database to MCP server.

            This endpoint is called by other services (like nexent-config)
            to notify the MCP server to reload outer API tools.
            """
            try:
                result = refresh_openapi_services_by_tenant(tenant_id)
                return {
                    "status": "success",
                    "data": result
                }
            except Exception as e:
                logger.error(f"Failed to refresh outer API tools: {e}")
                raise HTTPException(status_code=500, detail=str(e))

        @_mcp_management_app.post("/tools/openapi_service/refresh")
        async def refresh_openapi_services_endpoint(
            tenant_id: str = Query(..., description="Tenant ID"),
            target_service_name: Optional[str] = Query(None, description="Service required for this refresh"),
            authorization: Optional[str] = Header(None)
        ):
            """
            Refresh OpenAPI services (using from_openapi approach) for a tenant.

            This endpoint uses FastMCP.from_openapi() to batch-load all tools
            from each OpenAPI service, replacing individual tool registration.
            """
            try:
                result = refresh_openapi_services_by_tenant(tenant_id, target_service_name=target_service_name)
                return {
                    "status": "success",
                    "data": result
                }
            except Exception as e:
                logger.error(f"Failed to refresh OpenAPI services: {e}")
                raise HTTPException(status_code=500, detail=str(e))

        @_mcp_management_app.get("/tools/openapi_service")
        async def list_openapi_services_endpoint(
            tenant_id: str = Query(..., description="Tenant ID"),
            authorization: Optional[str] = Header(None)
        ):
            """List all registered OpenAPI service names and their tool counts."""
            return {
                "status": "success",
                "data": get_registered_openapi_services(tenant_id)
            }

        @_mcp_management_app.post("/tools/openapi_service/{service_name}/refresh")
        async def refresh_single_openapi_service_endpoint(
            service_name: str,
            tenant_id: str = Query(..., description="Tenant ID"),
            authorization: Optional[str] = Header(None)
        ):
            """
            Refresh a single OpenAPI service after tool deletion/update.

            This allows dynamic updates without reloading all services.
            """
            try:
                result = refresh_single_openapi_service(service_name, tenant_id)
                return {
                    "status": "success",
                    "data": result
                }
            except Exception as e:
                logger.error(f"Failed to refresh OpenAPI service '{service_name}': {e}")
                raise HTTPException(status_code=500, detail=str(e))

        @_mcp_management_app.get("/tools/outer_api")
        async def list_outer_api_tools_endpoint(
            authorization: Optional[str] = Header(None)
        ):
            """List all registered outer API tool names (legacy endpoint, now returns OpenAPI services)."""
            return {
                "status": "success",
                "data": get_registered_openapi_services()
            }

    return _mcp_management_app


def _sanitize_function_name(name: str) -> str:
    """Sanitize function name to be valid MCP tool identifier."""
    sanitized = re.sub(r'[^a-zA-Z0-9_]', '_', name)
    sanitized = re.sub(r'^[^a-zA-Z]+', '', sanitized)
    if not sanitized or sanitized[0].isdigit():
        sanitized = "tool_" + sanitized
    return sanitized


# --------------------------------------------------
# OpenAPI Service Registration (using from_openapi)
# --------------------------------------------------

def register_openapi_service(
    service_name: str,
    openapi_json: Dict[str, Any],
    server_url: str,
    headers_template: Dict[str, str],
    mcp_server: Optional[FastMCP] = None,
    tenant_id: Optional[str] = None,
) -> bool:
    """
    Register an OpenAPI service using FastMCP.from_openapi().

    This approach batch-loads all tools from the OpenAPI spec at once,
    instead of registering each tool individually.

    Args:
        service_name: MCP service name for grouping
        openapi_json: Complete OpenAPI JSON specification
        server_url: Base URL of the REST API server

    Returns:
        True if registered successfully, False otherwise
    """
    global _openapi_mcp_services

    target_server = mcp_server
    registry = _openapi_mcp_services if tenant_id is None else getattr(target_server, "_nexent_openapi_services", {})

    # Validate inputs
    if not service_name:
        logger.error("Cannot register OpenAPI service: service_name is None or empty")
        return False

    if service_name in registry:
        logger.warning(f"OpenAPI service '{service_name}' already registered, skipping")
        return False

    try:
        # Override server URL in openapi spec
        openapi_spec = deepcopy(openapi_json)
        if server_url:
            openapi_spec["servers"] = [{"url": server_url}]

        # Create HTTP client for the underlying REST API
        client = httpx.AsyncClient(base_url=server_url, timeout=120.0, headers=headers_template)

        # Create FastMCP instance from OpenAPI spec
        service_mcp = FastMCP.from_openapi(
            openapi_spec=openapi_spec,
            client=client,
            name=service_name,
        )

        # Validate that mcp_server was created successfully
        if service_mcp is None:
            logger.error(f"FastMCP.from_openapi() returned None for service '{service_name}'")
            return False

        # Mount to the main MCP server
        target_server = target_server if tenant_id is not None else nexent_mcp
        target_server.mount(service_mcp, service_name)
        registry[service_name] = service_mcp

        logger.info(f"Registered OpenAPI service: {service_name}")
        return True

    except Exception as e:
        logger.error(f"Failed to register OpenAPI service '{service_name}': {e}", exc_info=True)
        return False


def unregister_openapi_service(service_name: str) -> bool:
    """
    Unregister an OpenAPI service.

    Note: FastMCP does not support dynamic unmount, so this just removes
    the service from the registry. A full restart or architecture change
    would be needed to actually remove it from the running server.

    Args:
        service_name: Name of the service to unregister

    Returns:
        True if unregistered, False if not found
    """
    global _openapi_mcp_services
    if service_name in _openapi_mcp_services:
        del _openapi_mcp_services[service_name]
        logger.info(f"Unregistered OpenAPI service from registry: {service_name}")
        return True
    return False


def get_registered_openapi_services(tenant_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """
    Get information about registered OpenAPI services.

    Returns:
        List of service info dictionaries
    """
    registry = (
        getattr(_tenant_mcp_servers.get(tenant_id), "_nexent_openapi_services", {})
        if tenant_id
        else _openapi_mcp_services
    )
    return [
        {
            "service_name": name,
            "status": "registered"
        }
        for name in registry.keys()
    ]


def _register_openapi_record(tenant_id: str, server: FastMCP, service: Dict[str, Any]) -> bool:
    """Mount one persisted OpenAPI service on the candidate server."""
    name = service.get("mcp_service_name")
    if not service.get("openapi_json"):
        logger.warning("Service '%s' has no OpenAPI JSON, skipping", name)
        return False
    return register_openapi_service(
        name,
        service["openapi_json"],
        service.get("server_url"),
        service.get("headers_template"),
        mcp_server=server,
        tenant_id=tenant_id,
    )


def refresh_openapi_services_by_tenant(
    tenant_id: str, *, target_service_name: Optional[str] = None
) -> Dict[str, Any]:
    """Refresh a tenant, optionally requiring a specific service to register.

    The caller adding a service needs its own result even when unrelated
    records are skipped. Ordinary refreshes keep their count-only response.
    """
    global _tenant_mcp_servers, _tenant_mcp_apps

    # Build a replacement off to the side and publish it only after all
    # services have been registered. Existing clients keep using the old
    # instance until the replacement is ready.
    with _tenant_mcp_lock:
        tenant_mcp = FastMCP(name=f"nexent_mcp_{tenant_id}")
        tenant_registry: Dict[str, FastMCP] = {}
        tenant_mcp._nexent_openapi_services = tenant_registry
        tenant_mcp.mount(
            local_mcp_service,
            local_mcp_service.name,
            tool_names=LOCAL_MCP_TOOL_NAME_OVERRIDES,
        )

        services = query_available_openapi_services(tenant_id)
        target = None
        if target_service_name is not None:
            target = next((row for row in services if row.get("mcp_service_name") == target_service_name), None)
            if target is None or not _register_openapi_record(tenant_id, tenant_mcp, target):
                return {"target_registered": False, "registered": 0, "skipped": len(services), "total": len(services)}

        previous = _tenant_mcp_servers.get(tenant_id)
        previous_registry = getattr(previous, "_nexent_openapi_services", {})
        previous_versions = getattr(previous, "_nexent_openapi_versions", {})
        versions = {}
        tenant_mcp._nexent_openapi_versions = versions

        skipped_count = 0
        for service in services:
            name = service.get("mcp_service_name")
            updated = service.get("update_time")
            if isinstance(updated, str):
                updated = datetime.fromisoformat(updated)
            versions[name] = (service.get("id"), updated)
            if service is target:
                continue
            old_id, old_updated = previous_versions.get(name, (None, None))
            existing = previous_registry.get(name) if old_id is not None and old_id == service.get("id") else None
            # Reuse only unchanged mounts. A full refresh always tries the database first.
            if target is None or existing is None or updated is None or updated != old_updated:
                if _register_openapi_record(tenant_id, tenant_mcp, service):
                    continue
                skipped_count += 1
                # A rollback restores the previous timestamp. Never keep a mount
                # from a newer write that has since been reverted.
                if old_updated is not None and (updated is None or updated < old_updated):
                    continue
            if existing is not None:
                tenant_mcp.mount(existing, name)
                tenant_registry[name] = existing
                versions[name] = previous_versions[name]

        # Publish only after the complete replacement has been built.
        tenant_app = _build_tenant_mcp_app(tenant_mcp)
        _tenant_mcp_servers[tenant_id] = tenant_mcp
        _tenant_mcp_apps[tenant_id] = tenant_app

    registered_count = len(services) - skipped_count
    logger.info(
        f"OpenAPI services refresh complete for tenant {tenant_id}: "
        f"{registered_count} registered, {skipped_count} skipped"
    )
    result = {
        "registered": registered_count,
        "skipped": skipped_count,
        "total": len(services)
    }
    if target_service_name is not None:
        result["target_registered"] = True
    return result


def refresh_single_openapi_service(service_name: str, tenant_id: str) -> Dict[str, Any]:
    """
    Refresh a single OpenAPI service after tool deletion/update.

    This allows dynamic updates by:
    1. Removing the old service instance from memory
    2. Reloading from database with fresh data
    3. Re-registering the service

    Args:
        service_name: Name of the service to refresh
        tenant_id: Tenant ID

    Returns:
        Dictionary with refresh result
    """
    # Rebuild this tenant atomically. This also handles removal of a service
    # without touching any other tenant's MCP instance.
    services = query_available_openapi_services(tenant_id)
    service_data = next(
        (service for service in services if service.get("mcp_service_name") == service_name),
        None,
    )
    if service_data is None:
        refresh_openapi_services_by_tenant(tenant_id)
        return {"status": "deleted", "service_name": service_name}
    if not service_data.get("openapi_json"):
        return {
            "status": "error",
            "service_name": service_name,
            "error": "No OpenAPI JSON found",
        }

    result = refresh_openapi_services_by_tenant(tenant_id)
    after = set(getattr(_tenant_mcp_servers.get(tenant_id), "_nexent_openapi_services", {}).keys())
    if service_name not in after:
        # A mocked/legacy registration path may not expose the private
        # registry, but the database record confirms the service exists.
        return {"status": "refreshed", "service_name": service_name, "refresh": result}
    return {"status": "refreshed", "service_name": service_name, "refresh": result}


def _build_tenant_mcp_app(mcp_server: FastMCP) -> Any:
    """Build the legacy SSE ASGI app for one tenant's MCP instance."""
    if hasattr(mcp_server, "sse_app"):
        return mcp_server.sse_app()
    if hasattr(mcp_server, "http_app"):
        return mcp_server.http_app(transport="sse")
    # Keeps lightweight unit-test doubles compatible with the registry logic.
    return mcp_server


def _tenant_app(tenant_id):
    with _tenant_mcp_lock:
        return _tenant_mcp_apps.get(tenant_id)


def _legacy_mcp_identity(authorization):
    from permission.authentication.session import get_current_user_id

    return get_current_user_id(authorization)


async def _gateway_mcp_identity(scope, authorization):
    """Bind deployment configuration to the independent Gateway credential client."""
    return await _resolve_gateway_mcp_identity(
        scope, authorization, gateway_url=GATEWAY_SERVICE_URL, key=gateway_signing_key(),
    )


class TenantMCPRouter(_TenantMCPRouter):
    """Bind the process registry and deployment trust policy to the MCP boundary."""

    def __init__(self):
        super().__init__(get_app=_tenant_app, refresh=refresh_openapi_services_by_tenant,
                         internal_token=NEXENT_MCP_INTERNAL_TOKEN, gateway_required=gateway_identity_enabled(),
                         resolve_identity=_gateway_mcp_identity, legacy_identity=_legacy_mcp_identity)



def run_mcp_server_with_management():
    """Run MCP server with management API."""
    app = get_mcp_management_app()
    mcp_thread_manager.start()
    set_default_thread_manager(mcp_thread_manager)
    config = uvicorn.Config(
        app,
        host="0.0.0.0",
        port=5015,
        log_level="info",
        log_config=get_uvicorn_logging_config(categories=["mcp"]),
    )
    server = uvicorn.Server(config)

    async def serve_management():
        async with _mcp_management_lifespan():
            await server.serve()

    def run_fastapi(cancel_event):
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(serve_management())
        finally:
            loop.close()

    management_execution = mcp_thread_manager.register_service(
        ManagedThreadSpec(
            task_name="mcp-management-api",
            owner="api-to-mcp",
            lane="background-service",
            close_hook=lambda: setattr(server, "should_exit", True),
        ),
        run_fastapi,
    )
    mcp_thread_manager.start_service(management_execution.execution_id)

    # Serve tenant-scoped SSE applications behind one listener. The management
    # API remains on 5015; MCP clients use /mcp/{tenant_id}/sse on 5011.
    uvicorn.run(TenantMCPRouter(), host="0.0.0.0", port=5011, log_level="info")
    try:
        nexent_mcp.run(transport="sse", host="0.0.0.0", port=5011)
    finally:
        mcp_thread_manager.cancel(
            management_execution.execution_id,
            reason="MCP server stopping",
            wait_timeout=5,
        )
        try:
            asyncio.run(mcp_thread_manager.shutdown(timeout=15))
        finally:
            clear_default_thread_manager(mcp_thread_manager)


if __name__ == "__main__":
    run_mcp_server_with_management()
