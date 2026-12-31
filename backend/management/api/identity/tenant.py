# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""
Tenant management API endpoints
"""

from contracts.errors.exceptions import (
    ForbiddenError,
    NotFoundException,
    TenantResourceLimitError,
    UnauthorizedError,
    ValidationError,
    tenant_resource_limit_error_payload,
)
from agentos.errors import RuntimeServiceTimeoutError, RuntimeServiceUnavailableError
import logging
from typing import Optional

from fastapi import APIRouter, Body, Header, HTTPException, Request
from http import HTTPStatus
from starlette.responses import JSONResponse

from contracts.access.roles import has_any_role
from permission.authorization.roles import is_super_admin
from contracts.constants.constants import SU_ROLES
from contracts.access.identity import PaginationRequest, TenantCreateRequest, TenantUpdateRequest
from web.server.security_audit import record_security_event
from management.services.identity.tenants import (
    create_tenant,
    get_tenant_info_for_user,
    get_tenants_paginated_for_user,
    update_tenant_info_for_user,
    delete_tenant,
)
from permission.authentication.session import get_current_user_context

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/tenants", tags=["tenants"])


@router.post("", response_model=None)
async def create_tenant_endpoint(
    request: TenantCreateRequest, http_request: Request, authorization: Optional[str] = Header(None)
) -> JSONResponse:
    """
    Create a new tenant

    Args:
        request: Tenant creation request
        authorization: Bearer token for authentication

    Returns:
        JSONResponse: Created tenant information
    """
    try:
        # Get verified identity; only super administrators may create tenants
        user_id, operator_tenant_id, role = get_current_user_context(authorization)
        if not is_super_admin(role):
            raise ForbiddenError("Only super administrators can create tenants")

        # Create tenant
        tenant_info = create_tenant(
            tenant_name=request.tenant_name,
            created_by=user_id,
            skill_ids=request.skill_ids,
            skill_names=request.skill_names,
            locale=request.locale,
        )

        logger.info(f"Created tenant {tenant_info['tenant_id']} by user {user_id}")

        record_security_event(
            "tenant_create",
            request=http_request,
            user_id=user_id,
            tenant_id=operator_tenant_id,
            details={"tenant_id": (tenant_info or {}).get("tenant_id"), "tenant_name": request.tenant_name},
        )
        return JSONResponse(
            status_code=HTTPStatus.CREATED, content={"message": "Tenant created successfully", "data": tenant_info}
        )

    except UnauthorizedError as exc:
        logger.warning(f"Unauthorized tenant creation attempt: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(exc))
    except TenantResourceLimitError as exc:
        logger.warning("Tenant creation rejected by resource limit: %s", exc)
        return JSONResponse(
            status_code=HTTPStatus.TOO_MANY_REQUESTS,
            content=tenant_resource_limit_error_payload(exc),
        )
    except ValidationError as exc:
        logger.warning(f"Tenant creation validation error: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(exc))
    except ForbiddenError as exc:
        raise HTTPException(status_code=HTTPStatus.FORBIDDEN, detail=str(exc)) from exc
    except Exception as exc:
        logger.error(f"Unexpected error during tenant creation: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Failed to create tenant")


@router.get("/{tenant_id}")
async def get_tenant_endpoint(
    tenant_id: str,
    authorization: Optional[str] = Header(None),
) -> JSONResponse:
    """
    Get tenant information by tenant ID

    Args:
        tenant_id: Tenant identifier

    Returns:
        JSONResponse: Tenant information
    """
    try:
        _, requester_tenant_id, requester_role = get_current_user_context(authorization)
        tenant_info = get_tenant_info_for_user(
            tenant_id,
            requester_tenant_id=requester_tenant_id,
            requester_role=requester_role,
        )

        return JSONResponse(
            status_code=HTTPStatus.OK, content={"message": "Tenant retrieved successfully", "data": tenant_info}
        )

    except UnauthorizedError as exc:
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(exc))
    except ForbiddenError as exc:
        raise HTTPException(status_code=HTTPStatus.FORBIDDEN, detail=str(exc))
    except NotFoundException as exc:
        logger.warning(f"Tenant not found: {tenant_id}")
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(exc))
    except Exception as exc:
        logger.error(f"Unexpected error retrieving tenant {tenant_id}: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Failed to retrieve tenant")


@router.post("/tenant-list")
async def get_all_tenants_endpoint(
    pagination: PaginationRequest = Body(...),
    authorization: Optional[str] = Header(None),
) -> JSONResponse:
    """
    Get all tenants with pagination support

    Args:
        pagination: Pagination parameters (page, page_size)

    Returns:
        JSONResponse: Paginated list of tenants with total count
    """
    try:
        _, _, requester_role = get_current_user_context(authorization)
        result = get_tenants_paginated_for_user(
            page=pagination.page,
            page_size=pagination.page_size,
            requester_role=requester_role,
        )

        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={
                "message": "Tenants retrieved successfully",
                "data": result["data"],
                "total": result["total"],
                "page": result["page"],
                "page_size": result["page_size"],
                "total_pages": result["total_pages"],
            },
        )

    except UnauthorizedError as exc:
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(exc))
    except ForbiddenError as exc:
        raise HTTPException(status_code=HTTPStatus.FORBIDDEN, detail=str(exc))
    except Exception as exc:
        logger.error(f"Unexpected error retrieving tenants: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Failed to retrieve tenants")


@router.put("/{tenant_id}")
async def update_tenant_endpoint(
    tenant_id: str, request: TenantUpdateRequest, http_request: Request, authorization: Optional[str] = Header(None)
) -> JSONResponse:
    """
    Update tenant information

    Args:
        tenant_id: Tenant identifier
        request: Tenant update request
        authorization: Bearer token for authentication

    Returns:
        JSONResponse: Updated tenant information
    """
    try:
        # Get verified identity; role and tenant-scoped authorization is
        # enforced by the service layer (SU: any tenant, ADMIN: own tenant).
        user_id, operator_tenant_id, role = get_current_user_context(authorization)

        # Update tenant
        updated_tenant = update_tenant_info_for_user(
            tenant_id=tenant_id,
            tenant_name=request.tenant_name,
            requester_tenant_id=operator_tenant_id,
            requester_role=role,
            updated_by=user_id,
        )

        logger.info(f"Updated tenant {tenant_id} by user {user_id}")

        record_security_event(
            "tenant_update",
            request=http_request,
            user_id=user_id,
            tenant_id=operator_tenant_id,
            details={"tenant_id": tenant_id, "tenant_name": request.tenant_name},
        )
        return JSONResponse(
            status_code=HTTPStatus.OK, content={"message": "Tenant updated successfully", "data": updated_tenant}
        )

    except NotFoundException as exc:
        logger.warning(f"Tenant not found for update: {tenant_id}")
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(exc))
    except ValidationError as exc:
        logger.warning(f"Tenant update validation error: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(exc))
    except ForbiddenError as exc:
        raise HTTPException(status_code=HTTPStatus.FORBIDDEN, detail=str(exc)) from exc
    except UnauthorizedError as exc:
        logger.warning(f"Unauthorized tenant update attempt: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(exc))
    except Exception as exc:
        logger.error(f"Unexpected error during tenant update: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Failed to update tenant")


@router.delete("/{tenant_id}")
async def delete_tenant_endpoint(
    tenant_id: str, http_request: Request, authorization: Optional[str] = Header(None)
) -> JSONResponse:
    """
    Delete tenant and all associated resources

    This will:
    - Delete all users in the tenant
    - Delete all groups in the tenant
    - Delete all models in the tenant
    - Delete all knowledge bases in the tenant
    - Delete all agents in the tenant
    - Delete all MCP configurations in the tenant
    - Delete all invitation codes in the tenant
    - Delete all tenant configurations

    Args:
        tenant_id: Tenant identifier
        authorization: Bearer token for authentication

    Returns:
        JSONResponse: Deletion result
    """
    try:
        user_id, operator_tenant_id, role = get_current_user_context(authorization)
        if not is_super_admin(role):
            raise ForbiddenError("Only super administrators can delete tenants")

        # Perform tenant deletion with all associated resources
        await delete_tenant(tenant_id, deleted_by=user_id)

        logger.info(f"Deleted tenant {tenant_id} and all associated resources by user {user_id}")

        record_security_event(
            "tenant_delete",
            request=http_request,
            user_id=user_id,
            tenant_id=operator_tenant_id,
            details={"tenant_id": tenant_id},
        )
        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={"message": "Tenant deleted successfully", "data": {"tenant_id": tenant_id}},
        )

    except NotFoundException as exc:
        logger.warning(f"Tenant not found for deletion: {tenant_id}")
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(exc))
    except ValidationError as exc:
        logger.warning(f"Tenant deletion validation error: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(exc))
    except ForbiddenError as exc:
        raise HTTPException(status_code=HTTPStatus.FORBIDDEN, detail=str(exc)) from exc
    except UnauthorizedError as exc:
        logger.warning(f"Unauthorized tenant deletion attempt: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(exc))
    except RuntimeServiceUnavailableError as exc:
        logger.error(f"Tenant deletion unavailable for tenant {tenant_id}: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    except RuntimeServiceTimeoutError as exc:
        logger.error(f"Tenant deletion timed out for tenant {tenant_id}: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.GATEWAY_TIMEOUT, detail=str(exc)) from exc
    except Exception as exc:
        logger.error(f"Unexpected error during tenant deletion: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Failed to delete tenant")
