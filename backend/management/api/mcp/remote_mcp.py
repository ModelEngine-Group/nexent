# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import logging
import json
import asyncio
from typing import Annotated, Optional

from fastapi import APIRouter, Header, HTTPException, UploadFile, File, Form, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from http import HTTPStatus
from nexent.core.concurrency import run_blocking
from pydantic import ValidationError as PydanticValidationError

from contracts.constants.environment import ENABLE_UPLOAD_IMAGE
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException, MCPConnectionError, MCPNameIllegal, MCPContainerError, McpNotFoundError, McpValidationError, McpNameConflictError, McpPortConflictError, UnauthorizedError, TenantResourceLimitError, ForbiddenError, ValidationError
from contracts.access.resource_grant import ResourceGrantRequest
from contracts.agent.tool import MCPConfigRequest, AddMcpServiceRequest, AddContainerMcpServiceRequest, UpdateMcpServiceRequest, EnableMcpServiceRequest, DisableMcpServiceRequest, HealthcheckMcpServiceRequest, TestMcpConnectionRequest
from permission.resources.access import resource_read_tenant
from management.services.mcp.access import load_visible_mcp_record, require_visible_container
from management.services.mcp.errors import format_mcp_connection_error
from management.services.mcp.service import get_remote_mcp_server_list, check_mcp_health_and_update_db, delete_mcp_by_container_id, upload_and_start_mcp_image, update_remote_mcp_server_list, attach_mcp_container_permissions, get_mcp_record_by_id, list_mcp_service_tools_by_id, refresh_mcp_service_tool_count, add_container_mcp_service, update_mcp_service, update_mcp_service_enabled, delete_mcp_service, check_mcp_service_health, test_mcp_connection, check_container_port_conflict, suggest_container_port
from management.services.mcp.registration import add_mcp_service
from management.services.mcp.service import list_visible_mcp_records
from management.services.tool.discovery import get_tool_from_remote_mcp_server
from management.services.tool.description import enrich_mcp_tools
from management.services.mcp.containers import MCPContainerManager
from web.server.security_audit import record_security_event
from permission.authentication.session import get_current_user_info

router = APIRouter(prefix="/mcp")
logger = logging.getLogger("remote_mcp_app")

_MCP_SERVICE_ID_DESC = Query(..., description="MCP service ID")


def _connection_failure(error: MCPConnectionError, *, read_only: bool = False) -> HTTPException:
    """Keep inventory probes generic and expose only known reasons to other callers."""
    detail = "MCP connection failed" if read_only else format_mcp_connection_error(error)
    logger.warning("MCP request failed (%s)", detail)
    return HTTPException(status_code=HTTPStatus.SERVICE_UNAVAILABLE, detail=detail)


def _connection_error_event(error: MCPConnectionError) -> str:
    data = {"status": "error", "detail": format_mcp_connection_error(error)}
    return f"data: {json.dumps(data)}\n\n"


def _as_mcp_resource_limit_exception(error: TenantResourceLimitError) -> AppException:
    """Convert the legacy quota exception to the standard API error envelope."""
    return AppException(
        ErrorCode.TENANT_RESOURCE_EXCEEDED,
        str(error),
        details=getattr(error, "details", None),
    )


def _require_visible_mcp(mcp_id: int, tenant_id: str, user_id: str, http_request) -> bool:
    """Check access and return whether the caller uses the read-only inventory view.

    Access comes from the unified grant table. A reader of the whole tenant
    inventory (``resource.inventory:read``) keeps reading every service, as
    the list route already does.
    """
    if resource_read_tenant(http_request, shared=True):
        return True
    load_visible_mcp_record(mcp_id, tenant_id, user_id)
    return False


def _form_grant(grant: str | None) -> ResourceGrantRequest | None:
    """Validate the JSON ``grant`` field of a multipart request like a JSON body field."""
    if not grant:
        return None
    try:
        return ResourceGrantRequest.model_validate_json(grant)
    except PydanticValidationError as exc:
        raise HTTPException(status_code=HTTPStatus.UNPROCESSABLE_ENTITY, detail=json.loads(exc.json())) from exc


# ---------------------------------------------------------------------------
# Tools Endpoint
# ---------------------------------------------------------------------------


@router.get("/tools")
async def get_tools_from_mcp(
    mcp_id: int = _MCP_SERVICE_ID_DESC, authorization: Optional[str] = Header(None), http_request: Request = None
):
    """
    Get tools from MCP server by MCP ID.
    """
    try:
        user_id, tenant_id, _ = get_current_user_info(authorization, http_request)
        read_only = _require_visible_mcp(mcp_id, tenant_id, user_id, http_request)

        tools_info = await list_mcp_service_tools_by_id(
            tenant_id=tenant_id,
            mcp_id=mcp_id,
        )
        enrich_mcp_tools(tools_info, tenant_id=tenant_id, user_id=user_id, mcp_id=mcp_id)

        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={
                "tools": [t.model_dump() if hasattr(t, "model_dump") else t for t in tools_info],
                "status": "success",
            },
        )
    except McpNotFoundError as e:
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(e))
    except MCPConnectionError as e:
        raise _connection_failure(e, read_only=read_only) from e
    except Exception as e:
        logger.error(f"get tools from MCP server failed, error: {e}")
        raise HTTPException(
            status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Failed to get tools from MCP server."
        )


# ---------------------------------------------------------------------------
# Tool Count Refresh Endpoint
# ---------------------------------------------------------------------------


@router.post("/refresh-tools")
async def refresh_mcp_tools_endpoint(
    mcp_id: int = _MCP_SERVICE_ID_DESC, authorization: Optional[str] = Header(None), http_request: Request = None
):
    """Connect to the MCP server, fetch tool names, and persist them to the record."""
    try:
        user_id, tenant_id, _ = get_current_user_info(authorization, http_request)
        # Refreshing only re-reads derived tool names, so a viewer may do it.
        read_only = _require_visible_mcp(mcp_id, tenant_id, user_id, http_request)
        await refresh_mcp_service_tool_count(
            tenant_id=tenant_id,
            user_id=user_id,
            mcp_id=mcp_id,
        )
        return JSONResponse(
            status_code=HTTPStatus.OK, content={"message": "Tool count refreshed", "status": "success"}
        )
    except McpNotFoundError as e:
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(e))
    except McpValidationError as e:
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(e))
    except MCPConnectionError as e:
        raise _connection_failure(e, read_only=read_only) from e
    except Exception as e:
        logger.error(f"Failed to refresh MCP tool count: {e}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Failed to refresh MCP tool count")


# ---------------------------------------------------------------------------
# Add Endpoints
# ---------------------------------------------------------------------------


@router.post("/add")
async def add_mcp_service_endpoint(
    payload: AddMcpServiceRequest, authorization: Optional[str] = Header(None), http_request: Request = None
):
    """
    Add an MCP service.
    Supports both remote MCP (URL-based) and local MCP (record-based).
    """
    try:
        user_id, tenant_id, _ = get_current_user_info(authorization, http_request)

        mcp_id = await add_mcp_service(
            tenant_id=tenant_id,
            user_id=user_id,
            name=payload.name,
            description=payload.description,
            source=payload.source.value if hasattr(payload.source, "value") else payload.source,
            server_url=payload.server_url,
            tags=payload.tags,
            authorization_token=payload.authorization_token,
            custom_headers=payload.custom_headers,
            container_config=payload.container_config,
            container_port=payload.container_port,
            registry_json=payload.registry_json,
            config_json=payload.config_json,
            market_id=payload.market_id,
            enabled=payload.enabled if payload.enabled is not None else False,
            group_ids=payload.group_ids,
            ingroup_permission=payload.ingroup_permission,
            shared_fields=payload.shared_fields,
            skip_health_check=payload.skip_health_check if payload.skip_health_check is not None else False,
            ssl_verify=payload.ssl_verify,
            grant=payload.grant,
        )

        # Credential-bearing fields (authorization_token, custom_headers,
        # container_config, config_json, registry_json) never reach the log;
        # server_url is the exfiltration channel itself and stays auditable.
        record_security_event(
            "mcp_add",
            request=http_request,
            user_id=user_id,
            tenant_id=tenant_id,
            details={
                "name": payload.name,
                "source": payload.source.value if hasattr(payload.source, "value") else payload.source,
                "server_url": payload.server_url,
                "enabled": payload.enabled if payload.enabled is not None else False,
                "market_id": payload.market_id,
            },
        )

        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={"message": "Successfully added MCP service", "status": "success", "mcp_id": mcp_id},
        )

    except MCPNameIllegal as e:
        logger.error(f"Failed to add MCP service: {e}")
        raise HTTPException(status_code=HTTPStatus.CONFLICT, detail="MCP name already exists")
    except MCPConnectionError as e:
        raise _connection_failure(e) from e
    except TenantResourceLimitError as e:
        logger.warning("MCP service creation rejected by tenant resource limit: %s", e)
        raise _as_mcp_resource_limit_exception(e) from e
    except McpValidationError as e:
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(e))
    except ValidationError as e:
        # A grant names a group that is inactive or belongs to another tenant.
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail={"code": "VALIDATION_ERROR"}) from e
    except Exception as e:
        logger.error(f"Failed to add MCP service: {e}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Failed to add MCP service")


@router.post("/add-from-config")
async def add_container_mcp_service_endpoint(
    payload: AddContainerMcpServiceRequest, authorization: Optional[str] = Header(None), http_request: Request = None
):
    """
    Add a container-based MCP service with full configuration.
    Endpoint path is kept as /add-from-config for backward compatibility.
    """
    try:
        user_id, tenant_id, _ = get_current_user_info(authorization, http_request)

        container_info = await add_container_mcp_service(
            tenant_id=tenant_id,
            user_id=user_id,
            name=payload.name,
            description=payload.description,
            source=payload.source.value if hasattr(payload.source, "value") else payload.source,
            tags=payload.tags,
            authorization_token=payload.authorization_token,
            registry_json=payload.registry_json,
            market_id=payload.market_id,
            port=payload.port,
            mcp_config=payload.mcp_config,
            group_ids=payload.group_ids,
            ingroup_permission=payload.ingroup_permission,
            shared_fields=payload.shared_fields,
            grant=payload.grant,
        )

        # mcp_config may carry credentials via env blocks and never reaches the log.
        record_security_event(
            "mcp_add",
            request=http_request,
            user_id=user_id,
            tenant_id=tenant_id,
            details={
                "name": payload.name,
                "source": payload.source.value if hasattr(payload.source, "value") else payload.source,
                "port": payload.port,
                "market_id": payload.market_id,
            },
        )

        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={
                "status": "success",
                "data": {
                    "service_name": container_info.get("service_name"),
                    "mcp_id": container_info.get("mcp_id"),
                    "mcp_url": container_info.get("mcp_url"),
                    "container_id": container_info.get("container_id"),
                    "container_name": container_info.get("container_name"),
                    "host_port": container_info.get("host_port"),
                },
            },
        )

    except McpNameConflictError as e:
        raise HTTPException(status_code=HTTPStatus.CONFLICT, detail=str(e))
    except McpPortConflictError as e:
        raise HTTPException(status_code=HTTPStatus.CONFLICT, detail=str(e))
    except McpValidationError as e:
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(e))
    except MCPContainerError as e:
        logger.error(f"Failed to start MCP container service: {e}")
        raise HTTPException(status_code=HTTPStatus.SERVICE_UNAVAILABLE, detail="Docker service unavailable")
    except MCPConnectionError as e:
        raise _connection_failure(e) from e
    except TenantResourceLimitError as e:
        logger.warning("Container MCP creation rejected by tenant resource limit: %s", e)
        raise _as_mcp_resource_limit_exception(e) from e
    except ValidationError as e:
        # A grant names a group that is inactive or belongs to another tenant.
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail={"code": "VALIDATION_ERROR"}) from e
    except Exception as e:
        logger.error(f"Failed to add container MCP service: {e}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Failed to add container MCP service")


@router.post("/add-from-config/stream")
async def add_container_mcp_service_stream_endpoint(
    payload: AddContainerMcpServiceRequest,
    authorization: Optional[str] = Header(None),
    http_request: Request = None,
):
    """Add a container MCP service while streaming its deployment state."""
    user_id, tenant_id, _ = get_current_user_info(authorization, http_request)

    async def generate_deployment_stream():
        container_started = asyncio.get_running_loop().create_future()

        async def on_container_started(container_info: dict) -> None:
            if not container_started.done():
                container_started.set_result(container_info)

        deployment_task = asyncio.create_task(
            add_container_mcp_service(
                tenant_id=tenant_id,
                user_id=user_id,
                name=payload.name,
                description=payload.description,
                source=payload.source.value if hasattr(payload.source, "value") else payload.source,
                tags=payload.tags,
                authorization_token=payload.authorization_token,
                registry_json=payload.registry_json,
                market_id=payload.market_id,
                port=payload.port,
                mcp_config=payload.mcp_config,
                group_ids=payload.group_ids,
                ingroup_permission=payload.ingroup_permission,
                shared_fields=payload.shared_fields,
                wait_for_ready=False,
                on_container_started=on_container_started,
                grant=payload.grant,
            )
        )

        try:
            done, _ = await asyncio.wait(
                {deployment_task, container_started},
                return_when=asyncio.FIRST_COMPLETED,
            )
            if deployment_task in done:
                await deployment_task

            container_info = container_started.result()
            yield f"data: {json.dumps({'status': 'container_started', 'data': container_info}, ensure_ascii=False)}\n\n"

            result = await deployment_task
            # Audit only after the deployment task fully succeeds; failures
            # stay in the business error logs.
            record_security_event(
                "mcp_add",
                request=http_request,
                user_id=user_id,
                tenant_id=tenant_id,
                details={
                    "name": payload.name,
                    "source": payload.source.value if hasattr(payload.source, "value") else payload.source,
                    "port": payload.port,
                    "market_id": payload.market_id,
                },
            )
            yield f"data: {json.dumps({'status': 'success', 'data': result}, ensure_ascii=False)}\n\n"
        except TenantResourceLimitError as exc:
            logger.warning("Streaming MCP creation rejected by tenant resource limit: %s", exc)
            error_event = {
                "status": "error",
                "code": ErrorCode.TENANT_RESOURCE_EXCEEDED.value,
                "message": "MCP service limit reached",
                "details": getattr(exc, "details", None),
            }
            yield f"data: {json.dumps(error_event, ensure_ascii=False)}\n\n"
        except MCPConnectionError as exc:
            yield _connection_error_event(exc)
        except Exception:
            # Keep internal exception details out of the externally visible SSE
            # payload; the server log retains the traceback for diagnostics.
            logger.exception("Failed to add container MCP service")
            yield f"data: {json.dumps({'status': 'error', 'detail': 'Failed to add container MCP service'}, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        generate_deployment_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )


# ---------------------------------------------------------------------------
# Update Endpoint
# ---------------------------------------------------------------------------


@router.put("/update")
async def update_mcp_service_endpoint(
    payload: UpdateMcpServiceRequest,
    tenant_id: Optional[str] = Query(None, description="Tenant ID for filtering (uses auth if not provided)"),
    authorization: Optional[str] = Header(None),
    http_request: Request = None,
):
    """Update an existing MCP service by ID."""
    try:
        user_id, auth_tenant_id, _ = get_current_user_info(authorization, http_request)
        effective_tenant_id = tenant_id or auth_tenant_id

        registered = await run_blocking(
            "repository-mcp-update", update_mcp_service,
            lane="control-io", owner="management.api.mcp.remote_mcp",
            tenant_id=effective_tenant_id,
            user_id=user_id,
            mcp_id=payload.mcp_id,
            new_name=payload.name,
            description=payload.description,
            server_url=payload.server_url,
            authorization_token=payload.authorization_token,
            custom_headers=payload.custom_headers,
            config_json=payload.config_json,
            tags=payload.tags,
            market_id=payload.market_id,
            group_ids=payload.group_ids,
            ingroup_permission=payload.ingroup_permission,
            shared_fields=payload.shared_fields,
            ssl_verify=payload.ssl_verify,
            grant=payload.grant,
        )

        if registered is True:
            from management.services.tool.configuration import update_tool_list

            try:
                await update_tool_list(tenant_id=effective_tenant_id, user_id=user_id, refresh_openapi=False)
            except Exception as exc:
                logger.warning("Could not update the tool catalog after MCP edit (%s)", type(exc).__name__)

        # authorization_token/custom_headers/config_json never reach the log;
        # server_url retargeting is the exfiltration channel and stays auditable.
        record_security_event(
            "mcp_update",
            request=http_request,
            user_id=user_id,
            tenant_id=effective_tenant_id,
            details={"mcp_id": payload.mcp_id, "name": payload.name, "server_url": payload.server_url},
        )

        return JSONResponse(
            status_code=HTTPStatus.OK, content={"message": "Successfully updated MCP service", "status": "success"}
        )

    except McpNotFoundError as e:
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(e))
    except ForbiddenError as e:
        raise HTTPException(status_code=HTTPStatus.FORBIDDEN, detail=str(e)) from e
    except McpNameConflictError as e:
        raise HTTPException(status_code=HTTPStatus.CONFLICT, detail=str(e))
    except McpValidationError as e:
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(e))
    except MCPConnectionError as e:
        raise _connection_failure(e) from e
    except ValidationError as e:
        # A grant names a group that is inactive or belongs to another tenant.
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail={"code": "VALIDATION_ERROR"}) from e
    except Exception as e:
        logger.error(f"Failed to update MCP service: {e}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Failed to update MCP service")


# ---------------------------------------------------------------------------
# Delete Endpoints
# ---------------------------------------------------------------------------


@router.delete("/{mcp_id}")
async def delete_mcp_by_id(
    mcp_id: int,
    tenant_id: Optional[str] = Query(None, description="Tenant ID for filtering (uses auth if not provided)"),
    authorization: Optional[str] = Header(None),
    http_request: Request = None,
):
    """Delete MCP service by ID."""
    try:
        user_id, auth_tenant_id, _ = get_current_user_info(authorization, http_request)
        effective_tenant_id = tenant_id or auth_tenant_id

        await delete_mcp_service(tenant_id=effective_tenant_id, user_id=user_id, mcp_id=mcp_id)

        record_security_event(
            "mcp_delete",
            request=http_request,
            user_id=user_id,
            tenant_id=effective_tenant_id,
            details={"mcp_id": mcp_id},
        )

        return JSONResponse(
            status_code=HTTPStatus.OK, content={"message": "Successfully deleted MCP service", "status": "success"}
        )
    except McpNotFoundError as e:
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(e))
    except ForbiddenError as e:
        raise HTTPException(status_code=HTTPStatus.FORBIDDEN, detail=str(e))
    except Exception as e:
        logger.error(f"Failed to delete MCP service: {e}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Failed to delete MCP service")


@router.delete("/container/{container_id}")
async def stop_mcp_container(
    container_id: str,
    tenant_id: Optional[str] = Query(None, description="Tenant ID for filtering (uses auth if not provided)"),
    authorization: Optional[str] = Header(None),
    http_request: Request = None,
):
    """Stop and remove MCP container."""
    try:
        user_id, auth_tenant_id, _ = get_current_user_info(authorization, http_request)
        effective_tenant_id = tenant_id or auth_tenant_id

        try:
            container_manager = MCPContainerManager()
        except MCPContainerError as e:
            logger.error(f"Failed to initialize container manager: {e}")
            raise HTTPException(status_code=HTTPStatus.SERVICE_UNAVAILABLE, detail="Docker service unavailable")

        success = await container_manager.stop_mcp_container(container_id)

        if success:
            await delete_mcp_by_container_id(
                tenant_id=effective_tenant_id,
                user_id=user_id,
                container_id=container_id,
            )
            record_security_event(
                "mcp_container_delete",
                request=http_request,
                user_id=user_id,
                tenant_id=effective_tenant_id,
                details={"container_id": container_id},
            )
            return JSONResponse(
                status_code=HTTPStatus.OK,
                content={
                    "message": "Container and MCP service stopped successfully",
                    "status": "success",
                },
            )
        else:
            return JSONResponse(
                status_code=HTTPStatus.NOT_FOUND,
                content={"message": "Container not found", "status": "error"},
            )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to stop container: {e}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=f"Failed to stop container: {str(e)}")


# ---------------------------------------------------------------------------
# List Endpoints
# ---------------------------------------------------------------------------


@router.get("/list")
async def get_mcp_list(
    tenant_id: Optional[str] = Query(None, description="Tenant ID for filtering (uses auth if not provided)"),
    authorization: Optional[str] = Header(None),
    http_request: Request = None,
    installation_status_only: bool = False,
):
    """
    Get list of MCP services.
    Returns remote MCP list with full details including container_id, description,
    enabled, source, update_time, tags, container_port, registry_json, config_json,
    container_status, and authorization_token.
    """
    try:
        user_id, auth_tenant_id, _ = get_current_user_info(authorization, http_request)
        if installation_status_only:
            records, _ = await run_blocking(
                "repository-mcp-installation-status", list_visible_mcp_records, auth_tenant_id, user_id,
                lane="control-io", owner="management.api.mcp.remote_mcp",
            )
            return JSONResponse(content={
                "status": "success",
                "remote_mcp_server_list": [
                    {"market_id": record["market_id"], "enabled": bool(record.get("enabled"))}
                    for record in records if record.get("market_id") is not None
                ],
            })
        effective_tenant_id = tenant_id or auth_tenant_id

        if authorized_tenant := resource_read_tenant(http_request, shared=True):
            remote_mcp_list = await get_remote_mcp_server_list(
                tenant_id=authorized_tenant, is_need_auth=False, include_author=True,
            )
            for record in remote_mcp_list:
                record.update(permission="READ_ONLY", registry_json=None, config_json=None, shared_fields=None)
        else:
            remote_mcp_list = await get_remote_mcp_server_list(
                tenant_id=effective_tenant_id, user_id=user_id, is_need_auth=True, include_author=True,
            )

        from management.services.repository.reviews import attach_latest_reviews
        attach_latest_reviews(remote_mcp_list, "mcp", "mcp_id", user_id, effective_tenant_id)

        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={
                "remote_mcp_server_list": remote_mcp_list,
                "enable_upload_image": ENABLE_UPLOAD_IMAGE,
                "status": "success",
            },
        )
    except UnauthorizedError as e:
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except Exception as e:
        logger.error(f"Failed to get MCP list: {e}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Failed to get MCP list")


@router.get("/record/{mcp_id}")
async def get_mcp_record(
    mcp_id: int,
    tenant_id: Optional[str] = Query(None, description="Tenant ID for filtering (uses auth if not provided)"),
    authorization: Optional[str] = Header(None),
    http_request: Request = None,
):
    """Get single MCP record by ID."""
    try:
        user_id, auth_tenant_id, _ = get_current_user_info(authorization, http_request)
        effective_tenant_id = tenant_id or auth_tenant_id

        mcp_record = await get_mcp_record_by_id(mcp_id=mcp_id, tenant_id=effective_tenant_id, user_id=user_id)

        if not mcp_record:
            raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail="MCP record not found")

        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={
                "mcp_name": mcp_record.get("mcp_name"),
                "mcp_server": mcp_record.get("mcp_server"),
                "authorization_token": mcp_record.get("authorization_token"),
                "custom_headers": mcp_record.get("custom_headers"),
                "ssl_verify": mcp_record.get("ssl_verify", True),
                "status": "success",
            },
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get MCP record: {e}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Failed to get MCP record")


@router.get("/containers")
async def list_mcp_containers(
    tenant_id: Optional[str] = Query(None, description="Tenant ID for filtering (uses auth if not provided)"),
    authorization: Optional[str] = Header(None),
    http_request: Request = None,
):
    """List all MCP containers for the current tenant."""
    try:
        user_id, auth_tenant_id, _ = get_current_user_info(authorization, http_request)
        effective_tenant_id = resource_read_tenant(http_request, shared=True) or tenant_id or auth_tenant_id

        try:
            container_manager = MCPContainerManager()
        except MCPContainerError as e:
            logger.error(f"Failed to initialize container manager: {e}")
            raise HTTPException(status_code=HTTPStatus.SERVICE_UNAVAILABLE, detail="Docker service unavailable")

        containers = container_manager.list_mcp_containers(tenant_id=effective_tenant_id)
        containers = attach_mcp_container_permissions(
            containers=containers,
            tenant_id=effective_tenant_id,
            user_id=user_id,
        )

        return JSONResponse(status_code=HTTPStatus.OK, content={"containers": containers, "status": "success"})
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to list containers: {e}")
        raise HTTPException(
            status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=f"Failed to list containers: {str(e)}"
        )


@router.get("/container/{container_id}/logs")
async def get_container_logs(
    container_id: str,
    tail: int = 100,
    follow: bool = Query(True, description="Whether to follow logs in real-time"),
    tenant_id: Optional[str] = Query(None, description="Tenant ID for filtering (uses auth if not provided)"),
    authorization: Optional[str] = Header(None),
    http_request: Request = None,
):
    """Get logs from MCP container via SSE stream."""
    try:
        user_id, auth_tenant_id, _ = get_current_user_info(authorization, http_request)
        inventory_tenant = resource_read_tenant(http_request)
        effective_tenant_id = inventory_tenant or tenant_id or auth_tenant_id

        try:
            container_manager = MCPContainerManager()
        except MCPContainerError as e:
            logger.error(f"Failed to initialize container manager: {e}")
            raise HTTPException(status_code=HTTPStatus.SERVICE_UNAVAILABLE, detail="Docker service unavailable")

        # The daemon serves every tenant. A container it does not report for the tenant of the request is
        # not found for the caller, whoever asks. An inventory reader may then read the logs of every
        # container of the tenant.
        if not any(
            container.get("container_id") == container_id
            for container in container_manager.list_mcp_containers(tenant_id=effective_tenant_id)
        ):
            raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail="MCP container not found")

        if not inventory_tenant:
            # A container without an MCP record is not a granted resource. One with a
            # record the caller cannot see is answered like a missing container.
            require_visible_container(
                tenant_id=effective_tenant_id, container_id=container_id, user_id=user_id,
            )

        async def generate_log_stream():
            """Generate SSE stream of container logs."""
            try:
                # Send a message immediately so clients can confirm the SSE
                # connection even before Docker emits its first log line.
                connected_payload = json.dumps({"logs": "", "status": "connected"}, ensure_ascii=False)
                yield f"data: {connected_payload}\n\n"

                async for log_line in container_manager.stream_container_logs(container_id, tail=tail, follow=follow):
                    payload = json.dumps({"logs": log_line, "status": "success"}, ensure_ascii=False)
                    yield f"data: {payload}\n\n"
            except Exception as stream_error:
                logger.error(f"Error in log stream: {stream_error}")
                error_payload = json.dumps(
                    {"logs": f"An error occurred while streaming container logs.", "status": "error"},
                    ensure_ascii=False,
                )
                yield f"data: {error_payload}\n\n"

        return StreamingResponse(
            generate_log_stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )
    except HTTPException:
        raise
    except McpNotFoundError:
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail="MCP container not found")
    except Exception as e:
        logger.error(f"Failed to get container logs: {e}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=f"Failed to get container logs.")


@router.get("/healthcheck")
async def check_mcp_health(
    mcp_id: int = _MCP_SERVICE_ID_DESC, authorization: Optional[str] = Header(None), http_request: Request = None
):
    """Check MCP service health by ID."""
    try:
        user_id, tenant_id, _ = get_current_user_info(authorization, http_request)
        read_only = _require_visible_mcp(mcp_id, tenant_id, user_id, http_request)

        health_status = await check_mcp_service_health(
            tenant_id=tenant_id,
            user_id=user_id,
            mcp_id=mcp_id,
            **({"persist_status": False} if read_only else {}),
        )

        return JSONResponse(
            status_code=HTTPStatus.OK, content={"status": "success", "data": {"health_status": health_status}}
        )
    except HTTPException:
        raise
    except McpNotFoundError as e:
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(e))
    except McpValidationError as e:
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(e))
    except MCPConnectionError as e:
        raise _connection_failure(e, read_only=read_only) from e
    except Exception as e:
        logger.error(f"Failed to check MCP health: {e}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Failed to check MCP health")


# ---------------------------------------------------------------------------
# Test Connection Endpoint
# ---------------------------------------------------------------------------


@router.post("/test-connection")
async def test_mcp_connection_endpoint(
    payload: TestMcpConnectionRequest,
    authorization: Annotated[Optional[str], Header()] = None,
    http_request: Request = None,
):
    """Lightweight MCP connectivity test. Performs only the initialize handshake.

    This is faster than a full health check (which calls list_tools()) and is
    intended for pre-install validation in the Quick Add modal.
    """
    try:
        get_current_user_info(authorization, http_request)

        success = await test_mcp_connection(
            server_url=payload.server_url,
            authorization_token=payload.authorization_token,
            custom_headers=payload.custom_headers,
            ssl_verify=payload.ssl_verify,
        )

        return JSONResponse(status_code=HTTPStatus.OK, content={"success": success})
    except Exception as e:
        reason = format_mcp_connection_error(e)
        logger.warning("MCP test connection failed (%s)", reason)
        return JSONResponse(
            status_code=HTTPStatus.OK, content={"success": False, "error": reason}
        )


# ---------------------------------------------------------------------------
# Port Management Endpoints
# ---------------------------------------------------------------------------


@router.get("/port/check")
async def check_mcp_port(
    port: int = Query(..., ge=1, le=65535), authorization: Optional[str] = Header(None), http_request: Request = None
):
    """Check if a port is available for MCP container."""
    try:
        get_current_user_info(authorization, http_request)
        available = check_container_port_conflict(port=port)
        no_cache_headers = {
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Pragma": "no-cache",
            "Expires": "0",
        }
        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={"status": "success", "data": {"available": available}},
            headers=no_cache_headers,
        )
    except McpValidationError as e:
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(e))
    except Exception as e:
        logger.error(f"Failed to check MCP port: {e}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Failed to check MCP port")


@router.get("/port/suggest")
async def suggest_mcp_port(authorization: Optional[str] = Header(None), http_request: Request = None):
    """Suggest an available port for MCP container."""
    try:
        get_current_user_info(authorization, http_request)
        port = suggest_container_port()
        return JSONResponse(status_code=HTTPStatus.OK, content={"status": "success", "data": {"port": port}})
    except McpPortConflictError as e:
        raise HTTPException(status_code=HTTPStatus.CONFLICT, detail=str(e))
    except Exception as e:
        logger.error(f"Failed to suggest MCP port: {e}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Failed to suggest MCP port")


# ---------------------------------------------------------------------------
# Enable/Disable Endpoints
# ---------------------------------------------------------------------------


@router.post("/enable")
async def enable_mcp_service(
    payload: EnableMcpServiceRequest, authorization: Optional[str] = Header(None), http_request: Request = None
):
    """Enable an MCP service by ID."""
    try:
        user_id, tenant_id, _ = get_current_user_info(authorization, http_request)

        await update_mcp_service_enabled(
            tenant_id=tenant_id,
            user_id=user_id,
            mcp_id=payload.mcp_id,
            enabled=True,
        )

        record_security_event(
            "mcp_enable",
            request=http_request,
            user_id=user_id,
            tenant_id=tenant_id,
            details={"mcp_id": payload.mcp_id},
        )

        return JSONResponse(status_code=HTTPStatus.OK, content={"status": "success"})
    except McpNotFoundError as e:
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(e))
    except ForbiddenError as e:
        raise HTTPException(status_code=HTTPStatus.FORBIDDEN, detail=str(e)) from e
    except McpNameConflictError as e:
        raise HTTPException(status_code=HTTPStatus.CONFLICT, detail=str(e))
    except McpPortConflictError as e:
        raise HTTPException(status_code=HTTPStatus.CONFLICT, detail=str(e))
    except McpValidationError as e:
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(e))
    except MCPConnectionError as e:
        raise _connection_failure(e) from e
    except Exception as e:
        logger.error(f"Failed to enable MCP service: {e}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Failed to update MCP service status")


@router.post("/disable")
async def disable_mcp_service(
    payload: DisableMcpServiceRequest, authorization: Optional[str] = Header(None), http_request: Request = None
):
    """Disable an MCP service by ID."""
    try:
        user_id, tenant_id, _ = get_current_user_info(authorization, http_request)

        await update_mcp_service_enabled(
            tenant_id=tenant_id,
            user_id=user_id,
            mcp_id=payload.mcp_id,
            enabled=False,
        )

        record_security_event(
            "mcp_disable",
            request=http_request,
            user_id=user_id,
            tenant_id=tenant_id,
            details={"mcp_id": payload.mcp_id},
        )

        return JSONResponse(status_code=HTTPStatus.OK, content={"status": "success"})
    except McpNotFoundError as e:
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(e))
    except ForbiddenError as e:
        raise HTTPException(status_code=HTTPStatus.FORBIDDEN, detail=str(e)) from e
    except McpValidationError as e:
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(e))
    except Exception as e:
        logger.error(f"Failed to disable MCP service: {e}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Failed to update MCP service status")


# ---------------------------------------------------------------------------
# Image Upload Endpoint
# ---------------------------------------------------------------------------

if ENABLE_UPLOAD_IMAGE:

    @router.post("/upload-image/stream")
    async def upload_mcp_image_stream(
        file: UploadFile = File(..., description="Docker image tar file"),
        port: int = Form(..., ge=1, le=65535),
        service_name: Optional[str] = Form(None),
        env_vars: Optional[str] = Form(None),
        group_ids: Optional[str] = Form(None),
        ingroup_permission: Optional[str] = Form(None),
        shared_fields: Optional[str] = Form(None),
        grant: Optional[str] = Form(None, description="Explicit grants of this MCP service, as JSON"),
        tenant_id: Optional[str] = Form(None),
        authorization: Optional[str] = Header(None),
        http_request: Request = None,
    ):
        """Upload an MCP image while streaming container creation state."""
        user_id, auth_tenant_id, _ = get_current_user_info(authorization, http_request)
        effective_tenant_id = tenant_id or auth_tenant_id
        grant_payload = _form_grant(grant)
        content = await file.read()

        async def generate_deployment_stream():
            container_started = asyncio.get_running_loop().create_future()

            async def on_container_started(container_info: dict) -> None:
                if not container_started.done():
                    container_started.set_result(container_info)

            deployment_task = asyncio.create_task(
                upload_and_start_mcp_image(
                    tenant_id=effective_tenant_id,
                    user_id=user_id,
                    file_content=content,
                    filename=file.filename,
                    port=port,
                    service_name=service_name,
                    env_vars=env_vars,
                    group_ids=group_ids,
                    ingroup_permission=ingroup_permission,
                    shared_fields=json.loads(shared_fields) if shared_fields else None,
                    wait_for_ready=False,
                    on_container_started=on_container_started,
                    grant=grant_payload,
                )
            )
            try:
                done, _ = await asyncio.wait(
                    {deployment_task, container_started},
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if deployment_task in done:
                    await deployment_task
                container_info = container_started.result()
                yield f"data: {json.dumps({'status': 'container_started', 'data': container_info}, ensure_ascii=False)}\n\n"
                result = await deployment_task
                # env_vars may carry credentials and never reaches the log.
                record_security_event(
                    "mcp_image_upload",
                    request=http_request,
                    user_id=user_id,
                    tenant_id=effective_tenant_id,
                    details={
                        "filename": file.filename,
                        "size": len(content),
                        "port": port,
                        "service_name": service_name,
                    },
                )
                yield f"data: {json.dumps({'status': 'success', 'data': result}, ensure_ascii=False)}\n\n"
            except (MCPNameIllegal, McpValidationError) as exc:
                logger.warning(f"MCP image upload validation failed: {exc}")
                detail = "Invalid MCP service name" if isinstance(exc, MCPNameIllegal) else "Invalid MCP image or configuration"
                if isinstance(exc, McpValidationError) and str(exc).startswith("The uploaded archive is not approved"):
                    detail = "The uploaded archive is not approved"
                yield f"data: {json.dumps({'status': 'error', 'detail': detail}, ensure_ascii=False)}\n\n"
            except MCPConnectionError as exc:
                yield _connection_error_event(exc)
            except Exception:
                # Keep internal exception details out of the externally visible SSE
                # payload; the server log retains the traceback for diagnostics.
                logger.exception("Failed to upload and start MCP container")
                yield f"data: {json.dumps({'status': 'error', 'detail': 'Failed to upload and start MCP container'}, ensure_ascii=False)}\n\n"

        return StreamingResponse(
            generate_deployment_stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
        )

    @router.post("/upload-image")
    async def upload_mcp_image(
        file: UploadFile = File(..., description="Docker image tar file"),
        port: int = Form(..., ge=1, le=65535, description="Host port to expose the MCP server on (1-65535)"),
        service_name: Optional[str] = Form(
            None, description="Name for the MCP service (auto-generated if not provided)"
        ),
        env_vars: Optional[str] = Form(None, description="Environment variables as JSON string"),
        group_ids: Optional[str] = Form(None, description="Comma-separated group IDs that can access this MCP"),
        ingroup_permission: Optional[str] = Form(None, description="Permission level: EDIT, READ_ONLY, PRIVATE"),
        shared_fields: Optional[str] = Form(None, description="JSON string of field-level sharing flags"),
        grant: Optional[str] = Form(
            None, description="Explicit grants of this MCP service, as JSON"
        ),
        tenant_id: Optional[str] = Form(None, description="Tenant ID for filtering (uses auth if not provided)"),
        authorization: Optional[str] = Header(None),
        http_request: Request = None,
    ):
        """
        Upload Docker image tar file and start MCP container.

        Container naming: {filename-without-extension}-{tenant-id[:8]}-{user-id[:8]}
        """
        try:
            user_id, auth_tenant_id, _ = get_current_user_info(authorization, http_request)
            effective_tenant_id = tenant_id or auth_tenant_id

            content = await file.read()

            result = await upload_and_start_mcp_image(
                tenant_id=effective_tenant_id,
                user_id=user_id,
                file_content=content,
                filename=file.filename,
                port=port,
                service_name=service_name,
                env_vars=env_vars,
                group_ids=group_ids,
                ingroup_permission=ingroup_permission,
                shared_fields=json.loads(shared_fields) if shared_fields else None,
                grant=_form_grant(grant),
            )

            # env_vars may carry credentials and never reaches the log; the
            # image filename/size document what was deployed.
            record_security_event(
                "mcp_image_upload",
                request=http_request,
                user_id=user_id,
                tenant_id=effective_tenant_id,
                details={"filename": file.filename, "size": len(content), "port": port, "service_name": service_name},
            )

            return JSONResponse(status_code=HTTPStatus.OK, content=result)

        except HTTPException:
            # An invalid ``grant`` form field is already answered with 422.
            raise
        except (ValueError, McpValidationError) as e:
            logger.error(f"Validation error: {e}")
            raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(e))
        except ValidationError as e:
            # A grant names a group that is inactive or belongs to another tenant.
            raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail={"code": "VALIDATION_ERROR"}) from e
        except MCPNameIllegal as e:
            logger.error(f"MCP name conflict: {e}")
            raise HTTPException(status_code=HTTPStatus.CONFLICT, detail=str(e))
        except MCPContainerError as e:
            logger.error(f"Container error: {e}")
            raise HTTPException(status_code=HTTPStatus.SERVICE_UNAVAILABLE, detail=str(e))
        except MCPConnectionError as e:
            raise HTTPException(
                status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=format_mcp_connection_error(e)
            ) from e
        except Exception as e:
            logger.error(f"Failed to upload and start MCP container: {e}")
            raise HTTPException(
                status_code=HTTPStatus.INTERNAL_SERVER_ERROR,
                detail=f"Failed to upload and start MCP container: {str(e)}",
            )
else:
    logger.info("MCP image upload feature is disabled (ENABLE_UPLOAD_IMAGE=false)")
