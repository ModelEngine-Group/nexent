# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from contracts.errors.exceptions import AppException, MCPConnectionError, NotFoundException, ValidationError, TokenExpiredError
from contracts.tool import KnowledgeOptionsRequest
from contracts.tool import ToolInstanceInfoRequest, ToolInstanceSearchRequest, ToolValidateRequest
import logging
from http import HTTPStatus
from typing import Optional, Dict, Any, List

from fastapi import APIRouter, Header, HTTPException, Body, Query, Request
from fastapi.responses import JSONResponse
from nexent.core.concurrency import run_blocking

from contracts.errors.exceptions import AppException, MCPConnectionError, NotFoundException, ValidationError, TokenExpiredError
from contracts.tool import ToolInstanceInfoRequest, ToolInstanceSearchRequest, ToolValidateRequest
from management.services.tool.configuration import (
    search_tool_info_impl,
    update_tool_info_impl,
    update_tool_list,
    list_all_tools,
    load_last_tool_config_impl,
    validate_tool_impl,
    import_openapi_service,
    list_openapi_services,
    delete_openapi_service,
    _refresh_openapi_services_in_mcp,
)
from contracts.tool import ToolDisplayTextUpdateRequest
from contracts.errors.exceptions import ForbiddenError
from management.services.tool.display_text import (
    UNSET,
    get_managed_display_text,
    update_display_text,
)
from contracts.errors.exceptions import AgentDraftEditError, ResourceBindingError
from management.db.identity.user_tenant import get_user_email_map
from management.services.monitor.audit import record_security_event
from management.services.permission.identity.session import get_current_user_id
from permissions.resource_access import resource_read_tenant

router = APIRouter(prefix="/tool")
logger = logging.getLogger("tool_config_app")


@router.get("/list")
async def list_tools_api(
    authorization: Optional[str] = Header(None),
    labels: Optional[str] = Query(None, description="Comma-separated label strings to filter tools (OR match)"),
    schema_version: Optional[int] = Query(None),
):
    """
    List all system tools from PG dataset, optionally filtered by labels.
    """
    try:
        user_id, tenant_id = get_current_user_id(authorization)
        label_list = [lbl.strip() for lbl in labels.split(",") if lbl.strip()] if labels else None
        options = {"canonical_schema": True} if schema_version == 2 else {}
        return await list_all_tools(tenant_id=tenant_id, labels=label_list, user_id=user_id, **options)
    except TokenExpiredError as e:
        logging.warning("Session expired")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except Exception as e:
        logging.error(f"Failed to get tool info, error in: {str(e)}")
        raise HTTPException(
            status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=f"Failed to get tool info, error in: {str(e)}"
        )


@router.post("/knowledge-options")
async def knowledge_options(request: KnowledgeOptionsRequest, authorization: Optional[str] = Header(None)):
    from management.services.tool.knowledge_options import list_knowledge_options

    user_id, tenant_id = get_current_user_id(authorization)
    try:
        return await run_blocking(
            "draft-knowledge-options", list_knowledge_options, request, tenant_id, user_id,
            lane="control-io", owner="management.api.tool.tool_config",
        )
    except (AgentDraftEditError, ResourceBindingError) as exc:
        raise HTTPException(status_code=403, detail="Draft connection unavailable") from exc
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail="Invalid knowledge selection") from exc
    except AppException as exc:
        raise HTTPException(status_code=502, detail="Knowledge provider unavailable") from exc


@router.post("/search")
async def search_tool_info_api(
    request: ToolInstanceSearchRequest,
    authorization: Optional[str] = Header(None),
    schema_version: Optional[int] = Query(None),
):
    try:
        user_id, tenant_id = get_current_user_id(authorization)
        return await run_blocking(
            "search-tool-config",
            search_tool_info_impl,
            request.agent_id,
            request.tool_id,
            tenant_id,
            user_id,
            lane="control-io",
            owner="management.api.tool.tool_config",
            **({"canonical_schema": True} if schema_version == 2 else {}),
        )
    except (HTTPException, AppException):
        raise
    except TokenExpiredError as e:
        logging.warning("Session expired")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except Exception as e:
        logging.error(f"Failed to search tool, error in: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Failed to search tool info")


@router.post("/update")
async def update_tool_info_api(
    request: ToolInstanceInfoRequest, http_request: Request, authorization: Optional[str] = Header(None)
):
    """
    Update an existing tool, create or update tool instance
    """
    try:
        user_id, tenant_id = get_current_user_id(authorization)
        # Tool params may embed API keys and never reach the log.
        record_security_event(
            "tool_config_update",
            request=http_request,
            user_id=user_id,
            tenant_id=tenant_id,
            details={"tool_id": request.tool_id, "agent_id": request.agent_id, "enabled": request.enabled},
        )
        return await run_blocking(
            "update-tool-config",
            update_tool_info_impl,
            request,
            tenant_id,
            user_id,
            lane="control-io",
            owner="management.api.tool.tool_config",
        )
    except ValidationError as exc:
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(exc)) from exc
    except (AgentDraftEditError, ResourceBindingError) as exc:
        status_code = (
            HTTPStatus.FORBIDDEN
            if exc.code in {"agent_read_only", "agent_deleted"}
            else HTTPStatus.NOT_FOUND
            if exc.code in {"agent_not_found", "resource_not_visible"}
            else HTTPStatus.BAD_REQUEST
        )
        raise HTTPException(
            status_code=status_code,
            detail={
                "code": exc.code,
                "message": "The requested draft resource cannot be updated.",
            },
        ) from exc
    except (HTTPException, AppException):
        raise
    except TokenExpiredError as e:
        logging.warning("Session expired")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except Exception as e:
        logging.error("Failed to update tool (%s)", type(e).__name__)
        raise HTTPException(
            status_code=HTTPStatus.INTERNAL_SERVER_ERROR,
            detail="Failed to update tool",
        ) from e


@router.get("/scan_tool")
async def scan_and_update_tool(authorization: Optional[str] = Header(None)):
    """Used to update the tool list and status"""
    try:
        user_id, tenant_id = get_current_user_id(authorization)
        await update_tool_list(tenant_id=tenant_id, user_id=user_id)
        return JSONResponse(
            status_code=HTTPStatus.OK, content={"message": "Successfully update tool", "status": "success"}
        )
    except MCPConnectionError as e:
        logger.error(f"MCP connection failed: {e}")
        raise HTTPException(status_code=HTTPStatus.SERVICE_UNAVAILABLE, detail="MCP connection failed")
    except Exception as e:
        logger.error(f"Failed to update tool: {e}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Failed to update tool")


@router.get("/load_config/{tool_id}")
async def load_last_tool_config(
    tool_id: int, authorization: Optional[str] = Header(None), schema_version: Optional[int] = Query(None),
):
    try:
        user_id, tenant_id = get_current_user_id(authorization)
        options = {"canonical_schema": True} if schema_version == 2 else {}
        tool_params = load_last_tool_config_impl(tool_id, tenant_id, user_id, **options)
        return JSONResponse(status_code=HTTPStatus.OK, content={"message": tool_params, "status": "success"})
    except ValueError:
        logger.error(f"Tool configuration not found for tool ID: {tool_id}")
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail="Tool configuration not found")
    except TokenExpiredError as e:
        logger.warning("Session expired")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except Exception as e:
        logger.error(f"Failed to load tool config: {e}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Failed to load tool config")


@router.post("/validate")
async def validate_tool(request: ToolValidateRequest, authorization: Optional[str] = Header(None)):
    """Validate specific tool based on source type"""
    try:
        user_id, tenant_id = get_current_user_id(authorization)
        result = await validate_tool_impl(request, tenant_id, user_id)

        return JSONResponse(status_code=HTTPStatus.OK, content=result)
    except (AgentDraftEditError, ResourceBindingError):
        raise HTTPException(status_code=HTTPStatus.FORBIDDEN, detail="Draft tool unavailable") from None
    except ValidationError as exc:
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(exc)) from None
    except MCPConnectionError as e:
        logger.error(f"MCP connection failed: {e}")
        raise HTTPException(status_code=HTTPStatus.SERVICE_UNAVAILABLE, detail=str(e))
    except NotFoundException as e:
        logger.error(f"Tool not found: {e}")
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(e))
    except Exception as e:
        logger.error(f"Failed to validate tool: {e}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=str(e))


# --------------------------------------------------
# OpenAPI Service Management (using from_openapi)
# --------------------------------------------------


@router.post("/openapi_service")
async def import_openapi_service_api(
    http_request: Request,
    openapi_service_request: Dict[str, Any] = Body(...),
    authorization: Optional[str] = Header(None),
):
    """
    Import OpenAPI JSON as an MCP service using FastMCP.from_openapi().

    All tools from the same OpenAPI spec will be grouped under the same
    mcp_service_name. When refreshing, all tools are registered together.

    Request Body:
        service_name: MCP service name for grouping tools
        server_url: Base URL of the REST API server
        openapi_json: Complete OpenAPI JSON specification
        service_description: Optional service description
        headers_template: Optional default headers template
        force_update: If True, replace all existing tools for this service
    """
    service_name = openapi_service_request.get("service_name")
    server_url = openapi_service_request.get("server_url")
    openapi_json = openapi_service_request.get("openapi_json")
    service_description = openapi_service_request.get("service_description")
    headers_template = openapi_service_request.get("headers_template")
    force_update = openapi_service_request.get("force_update", False)

    if not service_name:
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail="service_name is required")
    if not server_url:
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail="server_url is required")
    if not openapi_json:
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail="openapi_json is required")
    try:
        user_id, tenant_id = get_current_user_id(authorization)
        result = import_openapi_service(
            service_name=service_name,
            openapi_json=openapi_json,
            server_url=server_url,
            tenant_id=tenant_id,
            user_id=user_id,
            service_description=service_description,
            headers_template=headers_template,
            force_update=force_update,
        )

        mcp_result = _refresh_openapi_services_in_mcp(tenant_id)
        result["mcp_refresh"] = mcp_result

        # The agent configuration page reads the persisted tool list. Refreshing
        # the MCP runtime alone does not make newly imported tools selectable.
        await update_tool_list(tenant_id=tenant_id, user_id=user_id)

        # openapi_json/headers_template may embed auth material and never
        # reach the log; server_url is the endpoint the tools will call.
        record_security_event(
            "tool_openapi_register",
            request=http_request,
            user_id=user_id,
            tenant_id=tenant_id,
            details={"service_name": service_name, "server_url": server_url, "force_update": bool(force_update)},
        )

        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={"message": "OpenAPI service import successful", "status": "success", "data": result},
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to import OpenAPI service: {e}")
        raise HTTPException(
            status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=f"Failed to import OpenAPI service: {str(e)}"
        )


@router.get("/openapi_services")
async def list_openapi_services_api(authorization: Optional[str] = Header(None), request: Request = None):
    """
    List all OpenAPI services for the current tenant.
    """
    try:
        _, tenant_id = get_current_user_id(authorization)
        services = list_openapi_services(tenant_id)
        if resource_read_tenant(request, shared=True):
            fields = ("id", "mcp_service_name", "description")
            services = [{field: service.get(field) for field in fields} for service in services]
        return JSONResponse(status_code=HTTPStatus.OK, content={"message": "success", "data": services})
    except TokenExpiredError as e:
        logger.warning("Session expired")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to list OpenAPI services: {e}")
        raise HTTPException(
            status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=f"Failed to list OpenAPI services: {str(e)}"
        )


@router.delete("/openapi_service/{service_name}")
async def delete_openapi_service_api(
    service_name: str, http_request: Request, authorization: Optional[str] = Header(None)
):
    """
    Delete an OpenAPI service (all tools belonging to it).
    """
    try:
        user_id, tenant_id = get_current_user_id(authorization)
        deleted = delete_openapi_service(service_name, tenant_id, user_id)
        if not deleted:
            raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail="Service not found")
        # Refresh MCP service to reflect the deletion
        mcp_result = _refresh_openapi_services_in_mcp(tenant_id)
        record_security_event(
            "tool_openapi_delete",
            request=http_request,
            user_id=user_id,
            tenant_id=tenant_id,
            details={"service_name": service_name},
        )
        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={"message": "Service deleted successfully", "status": "success", "mcp_refresh": mcp_result},
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to delete OpenAPI service: {e}")
        raise HTTPException(
            status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=f"Failed to delete OpenAPI service: {str(e)}"
        )


@router.put("/labels")
async def update_tool_labels_api(
    tool_id: int = Body(..., embed=True),
    labels: List[str] = Body(..., embed=True),
    authorization: Optional[str] = Header(None),
):
    """
    Update labels for a specific tool. Replaces all labels with the provided list.
    """
    try:
        user_id, tenant_id = get_current_user_id(authorization)
        from management.db.tool.repository import update_tool_labels

        updated = update_tool_labels(tool_id, tenant_id, labels, user_id)
        if not updated:
            raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail="Tool not found or access denied")
        updated_by_name = get_user_email_map([user_id]).get(user_id, "")
        from management.services.permission.identity.display import load_cas_identities

        cas_identity = load_cas_identities([user_id]).get(user_id, {})
        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={
                "message": "Labels updated successfully",
                "status": "success",
                "labels": labels,
                "updated_by_name": updated_by_name,
                "updated_by_cas_username": cas_identity.get("cas_username"),
            },
        )
    except HTTPException:
        raise
    except TokenExpiredError as e:
        logger.warning("Session expired")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except Exception as e:
        logger.exception(f"Failed to update tool labels: {e}")
        raise HTTPException(
            status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=f"Failed to update tool labels: {str(e)}"
        )


@router.get("/managed_display_text")
async def get_managed_display_text_api(authorization: Optional[str] = Header(None)):
    """Return display text packs for system-managed tools (excluded from /tool/list)."""
    try:
        get_current_user_id(authorization)
        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={"display_text": get_managed_display_text(), "status": "success"},
        )
    except TokenExpiredError as e:
        logger.warning("Session expired")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except Exception as e:
        logger.exception(f"Failed to load managed display text: {e}")
        raise HTTPException(
            status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Failed to load managed display text"
        )


@router.put("/display_text")
async def update_tool_display_text_api(
    request: ToolDisplayTextUpdateRequest, authorization: Optional[str] = Header(None)
):
    """Edit an MCP tool's display text in one locale (stored as manual source)."""
    try:
        user_id, tenant_id = get_current_user_id(authorization)
        submitted = request.model_fields_set
        pack = update_display_text(
            tool_id=request.tool_id,
            locale=request.locale,
            display_name=request.display_name if "display_name" in submitted else UNSET,
            display_description=request.display_description if "display_description" in submitted else UNSET,
            tenant_id=tenant_id,
            user_id=user_id,
        )
        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={"display_text": pack, "status": "success"},
        )
    except HTTPException:
        raise
    except TokenExpiredError as e:
        logger.warning("Session expired")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except NotFoundException as e:
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(e))
    except ForbiddenError as e:
        raise HTTPException(status_code=HTTPStatus.FORBIDDEN, detail=str(e))
    except Exception as e:
        logger.exception(f"Failed to update tool display text: {e}")
        raise HTTPException(
            status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Failed to update tool display text"
        )
