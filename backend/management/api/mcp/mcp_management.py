# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
from contracts.errors.exceptions import MCPConnectionError, McpNameConflictError, McpNotFoundError, McpValidationError, UnauthorizedError
from contracts.tool import CommunityListRequest, CommunityPublishRequest, CommunityReviewActionRequest, CommunityReviewListRequest, CommunityStatusUpdateRequest, CommunityUpdateRequest
import logging
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from http import HTTPStatus

from contracts.errors.exceptions import MCPConnectionError, McpNameConflictError, McpNotFoundError, McpValidationError, UnauthorizedError, ForbiddenError
from contracts.tool import CommunityListRequest, CommunityPublishRequest, CommunityReviewActionRequest, CommunityReviewListRequest, CommunityStatusUpdateRequest, CommunityUpdateRequest
from management.services.repository.mcp.service import (
    list_community_mcp_services,
    list_community_mcp_tag_stats,
    approve_community_mcp_service,
    change_mcp_market_status,
    list_community_mcp_review_services,
    list_my_community_mcp_services,
    publish_community_mcp_service,
    reject_community_mcp_service,
    update_community_mcp_service,
    delete_community_mcp_service,
)
from management.db.mcp.market import increment_mcp_market_download_count
from contracts.errors.exceptions import ForbiddenError
from contracts.tool import McpBatchDeleteRequest
from management.services.mcp.service import delete_mcp_service
from management.services.monitor.audit import record_security_event
from management.services.permission.identity.session import get_current_user_info

router = APIRouter(prefix="/mcp-tools")
logger = logging.getLogger("mcp_management_app")


# ---------------------------------------------------------------------------
# Community Endpoints — Public listing
# ---------------------------------------------------------------------------


@router.get("/community/list")
async def list_community_mcp_services_api(
    query: CommunityListRequest = Depends(),
    authorization: Optional[str] = Header(None),
    http_request: Request = None,
):
    """List public community MCP services (shared only)."""
    try:
        user_id, tenant_id, _ = get_current_user_info(authorization, http_request)
        list_kwargs = dict(
            tenant_id=tenant_id,
            user_id=user_id,
            search=query.search,
            tag=query.tag,
            transport_type=query.transport_type,
            cursor=query.cursor,
            limit=query.limit,
        )
        if query.sort_by_published_time:
            list_kwargs["sort_by_published_time"] = True
        if query.page is not None:
            list_kwargs["page"] = query.page
        if query.deployment_type is not None:
            list_kwargs["deployment_type"] = query.deployment_type
        data = await list_community_mcp_services(**list_kwargs)
        return JSONResponse(status_code=HTTPStatus.OK, content={"status": "success", "data": data})
    except UnauthorizedError as exc:
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(exc))
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(f"Failed to list MCP community services: {exc}")
        raise HTTPException(
            status_code=HTTPStatus.INTERNAL_SERVER_ERROR,
            detail="Failed to list MCP community services",
        )


@router.get("/community/tags/stats")
async def list_community_mcp_tag_stats_api(
    authorization: Optional[str] = Header(None),
    http_request: Request = None,
):
    """Get community MCP tag statistics."""
    try:
        _, tenant_id, _ = get_current_user_info(authorization, http_request)
        stats = list_community_mcp_tag_stats(tenant_id=tenant_id)
        return JSONResponse(status_code=HTTPStatus.OK, content={"status": "success", "data": stats})
    except UnauthorizedError as exc:
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(exc))
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(f"Failed to list community MCP tag stats: {exc}")
        raise HTTPException(
            status_code=HTTPStatus.INTERNAL_SERVER_ERROR,
            detail="Failed to list community MCP tag stats",
        )


@router.get("/community/mine")
async def list_my_community_mcp_services_api(
    authorization: Optional[str] = Header(None),
    http_request: Request = None,
):
    """List MCP services published by the current user to the community."""
    try:
        user_id, tenant_id, _ = get_current_user_info(authorization, http_request)
        data = await list_my_community_mcp_services(
            tenant_id=tenant_id,
            user_id=user_id,
        )
        return JSONResponse(status_code=HTTPStatus.OK, content={"status": "success", "data": data})
    except UnauthorizedError as exc:
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(exc))
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(f"Failed to list my MCP community services: {exc}")
        raise HTTPException(
            status_code=HTTPStatus.INTERNAL_SERVER_ERROR,
            detail="Failed to list my MCP community services",
        )


# ---------------------------------------------------------------------------
# Community Endpoints — Review queue
# ---------------------------------------------------------------------------


@router.get("/community/review/list")
async def list_community_mcp_review_services_api(
    query: CommunityReviewListRequest = Depends(),
    authorization: Annotated[Optional[str], Header()] = None,
    http_request: Request = None,
):
    """List MCP community submissions for administrator review."""
    try:
        user_id, tenant_id, _ = get_current_user_info(authorization, http_request)
        data = await list_community_mcp_review_services(
            tenant_id=tenant_id,
            user_id=user_id,
            status=query.status,
            search=query.search,
            tag=query.tag,
            transport_type=query.transport_type,
            cursor=query.cursor,
            limit=query.limit,
        )
        return JSONResponse(status_code=HTTPStatus.OK, content={"status": "success", "data": data})
    except UnauthorizedError as exc:
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(exc))
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Failed to list MCP community review services")
        raise HTTPException(
            status_code=HTTPStatus.INTERNAL_SERVER_ERROR,
            detail="Failed to list MCP community review services",
        )


# ---------------------------------------------------------------------------
# Legacy endpoints (deprecated — defined before path-param routes for routing)
# ---------------------------------------------------------------------------


@router.post("/community/publish")
async def publish_community_mcp_service_api(
    payload: CommunityPublishRequest,
    authorization: Optional[str] = Header(None),
    http_request: Request = None,
):
    """[Deprecated] Publish a local MCP service to the community. Use POST /community."""
    try:
        user_id, tenant_id, _ = get_current_user_info(authorization, http_request)
        market_id = await publish_community_mcp_service(
            tenant_id=tenant_id,
            user_id=user_id,
            mcp_id=payload.mcp_id,
            name=payload.name,
            description=payload.description,
            tags=payload.tags,
            mcp_server=payload.mcp_server,
            config_json=payload.config_json,
            group_ids=payload.group_ids,
            ingroup_permission=payload.ingroup_permission,
            shared_fields=payload.shared_fields,
            content=payload.content,
        )
        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={"status": "success", "data": market_id},
        )
    except McpNotFoundError as exc:
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(exc))
    except ForbiddenError as exc:
        raise HTTPException(status_code=HTTPStatus.FORBIDDEN, detail=str(exc)) from exc
    except McpValidationError as exc:
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(exc))
    except McpNameConflictError as exc:
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(exc))
    except UnauthorizedError as exc:
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(exc))
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(f"Failed to publish MCP community service: {exc}")
        raise HTTPException(
            status_code=HTTPStatus.INTERNAL_SERVER_ERROR,
            detail="Failed to publish MCP community service",
        )


@router.put("/community/update")
async def update_community_mcp_service_legacy_api(
    payload: CommunityUpdateRequest,
    authorization: Optional[str] = Header(None),
    http_request: Request = None,
):
    """[Deprecated] Update a community MCP service. Use PUT /community/{market_id}."""
    try:
        user_id, tenant_id, _ = get_current_user_info(authorization, http_request)
        await update_community_mcp_service(
            tenant_id=tenant_id,
            user_id=user_id,
            market_id=payload.market_id,
            name=payload.name,
            description=payload.description,
            tags=payload.tags,
            registry_json=payload.registry_json,
            mcp_server=payload.mcp_server,
            config_json=payload.config_json,
            transport_type=payload.transport_type,
            group_ids=payload.group_ids,
            ingroup_permission=payload.ingroup_permission,
            shared_fields=payload.shared_fields,
            content=payload.content,
        )
        return JSONResponse(status_code=HTTPStatus.OK, content={"status": "success"})
    except McpNotFoundError as exc:
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(exc))
    except ForbiddenError as exc:
        raise HTTPException(status_code=HTTPStatus.FORBIDDEN, detail=str(exc)) from exc
    except McpValidationError as exc:
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(exc))
    except McpNameConflictError as exc:
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(exc))
    except UnauthorizedError as exc:
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(exc))
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(f"Failed to update MCP community service: {exc}")
        raise HTTPException(
            status_code=HTTPStatus.INTERNAL_SERVER_ERROR,
            detail="Failed to update MCP community service",
        )


@router.post("/batch_delete")
async def batch_delete_mcp_services_api(
    payload: McpBatchDeleteRequest,
    authorization: Optional[str] = Header(None),
    http_request: Request = None,
):
    """Delete selected local services and community listings independently."""
    try:
        user_id, tenant_id, _ = get_current_user_info(authorization, http_request)
    except UnauthorizedError as exc:
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail="Authentication required") from exc

    results = []
    for kind, target_id in dict.fromkeys((item.kind, item.id) for item in payload.items):
        result = {"kind": kind, "id": target_id}
        try:
            if kind == "local":
                await delete_mcp_service(tenant_id=tenant_id, user_id=user_id, mcp_id=target_id)
            else:
                await delete_community_mcp_service(tenant_id=tenant_id, user_id=user_id, market_id=target_id)
        except (McpNotFoundError, ForbiddenError, UnauthorizedError) as exc:
            message = (
                "MCP service not found"
                if isinstance(exc, McpNotFoundError)
                else "Not authorized to delete MCP service"
            )
            results.append({**result, "success": False, "message": message})
        except Exception:
            logger.exception("Failed to batch delete MCP %s %s", kind, target_id)
            results.append({**result, "success": False, "message": "Failed to delete MCP service"})
        else:
            record_security_event(
                "mcp_delete" if kind == "local" else "mcp_market_delete",
                request=http_request,
                user_id=user_id,
                tenant_id=tenant_id,
                details={"mcp_id" if kind == "local" else "market_id": target_id},
            )
            results.append({**result, "success": True})

    return JSONResponse(status_code=HTTPStatus.OK, content={"status": "success", "data": results})


@router.delete("/community/delete")
async def delete_community_mcp_service_legacy_api(
    market_id: int = Query(gt=0),
    authorization: Optional[str] = Header(None),
    http_request: Request = None,
):
    """[Deprecated] Delete a market MCP service. Use DELETE /community/{market_id}."""
    try:
        user_id, tenant_id, _ = get_current_user_info(authorization, http_request)
        await delete_community_mcp_service(
            tenant_id=tenant_id,
            user_id=user_id,
            market_id=market_id,
        )
        return JSONResponse(status_code=HTTPStatus.OK, content={"status": "success"})
    except McpNotFoundError as exc:
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(exc))
    except UnauthorizedError as exc:
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(exc))
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(f"Failed to delete MCP community service: {exc}")
        raise HTTPException(
            status_code=HTTPStatus.INTERNAL_SERVER_ERROR,
            detail="Failed to delete MCP community service",
        )


@router.post("/community/review/approve")
async def approve_community_mcp_service_api(
    payload: CommunityReviewActionRequest,
    authorization: Optional[str] = Header(None),
    http_request: Request = None,
):
    """[Deprecated] Approve an MCP community submission. Use PATCH /community/{id}/status."""
    try:
        user_id, tenant_id, _ = get_current_user_info(authorization, http_request)
        await approve_community_mcp_service(
            tenant_id=tenant_id,
            user_id=user_id,
            market_id=payload.review_id,
            content=payload.content,
        )
        return JSONResponse(status_code=HTTPStatus.OK, content={"status": "success"})
    except McpNotFoundError as exc:
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(exc))
    except UnauthorizedError as exc:
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(exc))
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(f"Failed to approve MCP community service: {exc}")
        raise HTTPException(
            status_code=HTTPStatus.INTERNAL_SERVER_ERROR,
            detail="Failed to approve MCP community service",
        )


@router.post("/community/review/reject")
async def reject_community_mcp_service_api(
    payload: CommunityReviewActionRequest,
    authorization: Optional[str] = Header(None),
    http_request: Request = None,
):
    """[Deprecated] Reject an MCP community submission. Use PATCH /community/{id}/status."""
    try:
        user_id, tenant_id, _ = get_current_user_info(authorization, http_request)
        await reject_community_mcp_service(
            tenant_id=tenant_id,
            user_id=user_id,
            market_id=payload.review_id,
            content=payload.content,
        )
        return JSONResponse(status_code=HTTPStatus.OK, content={"status": "success"})
    except McpNotFoundError as exc:
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(exc))
    except UnauthorizedError as exc:
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(exc))
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Failed to reject MCP community service")
        raise HTTPException(
            status_code=HTTPStatus.INTERNAL_SERVER_ERROR,
            detail="Failed to reject MCP community service",
        )


# ---------------------------------------------------------------------------
# Community Endpoints — RESTful resource operations
# ---------------------------------------------------------------------------


@router.post("/community")
async def create_community_mcp_service_api(
    payload: CommunityPublishRequest,
    authorization: Optional[str] = Header(None),
    http_request: Request = None,
):
    """Create a new community MCP listing (submits for review)."""
    try:
        user_id, tenant_id, _ = get_current_user_info(authorization, http_request)
        market_id = await publish_community_mcp_service(
            tenant_id=tenant_id,
            user_id=user_id,
            mcp_id=payload.mcp_id,
            name=payload.name,
            description=payload.description,
            tags=payload.tags,
            mcp_server=payload.mcp_server,
            config_json=payload.config_json,
            group_ids=payload.group_ids,
            ingroup_permission=payload.ingroup_permission,
            shared_fields=payload.shared_fields,
            content=payload.content,
        )
        # config_json may carry credentials via env blocks and never reaches
        # the log; mcp_server (the endpoint the MCP exposes) stays auditable.
        record_security_event(
            "mcp_market_publish",
            request=http_request,
            user_id=user_id,
            tenant_id=tenant_id,
            details={"review_id": market_id.get("review_id"), "mcp_id": payload.mcp_id},
        )
        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={"status": "success", "data": market_id},
        )
    except McpNotFoundError as exc:
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(exc))
    except ForbiddenError as exc:
        raise HTTPException(status_code=HTTPStatus.FORBIDDEN, detail=str(exc)) from exc
    except McpValidationError as exc:
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(exc))
    except McpNameConflictError as exc:
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(exc))
    except UnauthorizedError as exc:
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(exc))
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(f"Failed to create community MCP listing: {exc}")
        raise HTTPException(
            status_code=HTTPStatus.INTERNAL_SERVER_ERROR,
            detail="Failed to create community MCP listing",
        )


@router.put("/community/{market_id}")
async def update_community_mcp_service_api(
    market_id: int,
    payload: CommunityUpdateRequest,
    authorization: Optional[str] = Header(None),
    http_request: Request = None,
):
    """Update a community MCP listing and submit for re-review."""
    try:
        user_id, tenant_id, _ = get_current_user_info(authorization, http_request)
        await update_community_mcp_service(
            tenant_id=tenant_id,
            user_id=user_id,
            market_id=market_id,
            name=payload.name,
            description=payload.description,
            tags=payload.tags,
            registry_json=payload.registry_json,
            mcp_server=payload.mcp_server,
            config_json=payload.config_json,
            transport_type=payload.transport_type,
            group_ids=payload.group_ids,
            ingroup_permission=payload.ingroup_permission,
            shared_fields=payload.shared_fields,
            content=payload.content,
        )
        # config_json may carry credentials; content is free-form review text.
        record_security_event(
            "mcp_market_update",
            request=http_request,
            user_id=user_id,
            tenant_id=tenant_id,
            details={"market_id": market_id, "mcp_server": payload.mcp_server},
        )
        return JSONResponse(status_code=HTTPStatus.OK, content={"status": "success"})
    except McpNotFoundError as exc:
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(exc))
    except ForbiddenError as exc:
        raise HTTPException(status_code=HTTPStatus.FORBIDDEN, detail=str(exc)) from exc
    except McpValidationError as exc:
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(exc))
    except McpNameConflictError as exc:
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(exc))
    except UnauthorizedError as exc:
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(exc))
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(f"Failed to update community MCP listing: {exc}")
        raise HTTPException(
            status_code=HTTPStatus.INTERNAL_SERVER_ERROR,
            detail="Failed to update community MCP listing",
        )


@router.delete("/community/{market_id}")
async def delete_community_mcp_service_api(
    market_id: int,
    authorization: Optional[str] = Header(None),
    http_request: Request = None,
):
    """Delete a community MCP listing."""
    try:
        user_id, tenant_id, _ = get_current_user_info(authorization, http_request)
        await delete_community_mcp_service(
            tenant_id=tenant_id,
            user_id=user_id,
            market_id=market_id,
        )
        record_security_event(
            "mcp_market_delete",
            request=http_request,
            user_id=user_id,
            tenant_id=tenant_id,
            details={"market_id": market_id},
        )
        return JSONResponse(status_code=HTTPStatus.OK, content={"status": "success"})
    except McpNotFoundError as exc:
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(exc))
    except UnauthorizedError as exc:
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(exc))
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(f"Failed to delete community MCP listing: {exc}")
        raise HTTPException(
            status_code=HTTPStatus.INTERNAL_SERVER_ERROR,
            detail="Failed to delete community MCP listing",
        )


@router.patch("/community/{market_id}/status")
async def change_community_mcp_status_api(
    market_id: int,
    payload: CommunityStatusUpdateRequest,
    authorization: Optional[str] = Header(None),
    http_request: Request = None,
):
    """Change MCP listing status (approve, reject, withdraw, unshare)."""
    try:
        user_id, tenant_id, _ = get_current_user_info(authorization, http_request)
        await change_mcp_market_status(
            tenant_id=tenant_id,
            user_id=user_id,
            market_id=market_id,
            new_status=payload.status,
            content=payload.content,
        )
        # payload.content is free-form review text and never reaches the log.
        record_security_event(
            "mcp_market_status_update",
            request=http_request,
            user_id=user_id,
            tenant_id=tenant_id,
            details={"market_id": market_id, "status": payload.status},
        )
        return JSONResponse(status_code=HTTPStatus.OK, content={"status": "success"})
    except McpNotFoundError as exc:
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(exc))
    except McpNameConflictError as exc:
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(exc))
    except UnauthorizedError as exc:
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(exc))
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(f"Failed to change MCP listing status: {exc}")
        raise HTTPException(
            status_code=HTTPStatus.INTERNAL_SERVER_ERROR,
            detail="Failed to change MCP listing status",
        )


@router.post("/community/{market_id}/download")
async def increment_community_mcp_download_count_api(
    market_id: int,
    authorization: Optional[str] = Header(None),
    http_request: Request = None,
):
    """Increment the download counter when a user installs a community MCP."""
    try:
        user_id, tenant_id, _ = get_current_user_info(authorization, http_request)
        increment_mcp_market_download_count(market_id)
        record_security_event(
            "mcp_market_download",
            request=http_request,
            user_id=user_id,
            tenant_id=tenant_id,
            details={"market_id": market_id},
        )
        return JSONResponse(status_code=HTTPStatus.OK, content={"status": "success", "data": None})
    except UnauthorizedError as exc:
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(exc))
    except Exception as exc:
        logger.error(f"Failed to increment download count: {exc}")
        raise HTTPException(
            status_code=HTTPStatus.INTERNAL_SERVER_ERROR,
            detail="Failed to increment download count",
        )
