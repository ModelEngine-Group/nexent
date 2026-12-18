# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Role management API endpoints."""

import logging
from http import HTTPStatus
from typing import Optional

from fastapi import APIRouter, Header, HTTPException, Query
from starlette.responses import JSONResponse

from contracts.errors.exceptions import ForbiddenError, NotFoundException, ValidationError
from contracts.identity import (
    RoleCreateRequest,
    RoleListRequest,
    RoleUpdateRequest,
    RoleUserBindingRequest,
)
from management.services.permission.identity.custom_roles import (
    bind_role_users,
    create_role,
    delete_role,
    get_role_detail,
    get_role_options,
    list_role_members,
    list_roles,
    unbind_role_user,
    update_role,
)
from management.services.permission.identity.session import get_current_user_context


logger = logging.getLogger(__name__)
router = APIRouter(prefix="/roles", tags=["roles"])


def _actor(authorization: Optional[str]):
    user_id, tenant_id, roles = get_current_user_context(authorization)
    return user_id, tenant_id, roles


def _error(status: int, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail=message)


@router.post("/list")
async def list_roles_endpoint(
    request: RoleListRequest, authorization: Optional[str] = Header(None)
) -> JSONResponse:
    try:
        _, actor_tenant, roles = _actor(authorization)
        result = list_roles(
            roles,
            request.tenant_id,
            actor_tenant,
            search=request.search,
            role_type=request.role_type,
            page=request.page,
            page_size=request.page_size,
            sort_by=request.sort_by,
            sort_order=request.sort_order,
        )
        content = {"message": "Roles retrieved successfully", "data": result["roles"], "total": result["total"]}
        if request.page is not None and request.page_size is not None:
            content["pagination"] = {
                "page": request.page,
                "page_size": request.page_size,
                "total": result["total"],
                "total_pages": (result["total"] + request.page_size - 1) // request.page_size,
            }
        return JSONResponse(status_code=HTTPStatus.OK, content=content)
    except ForbiddenError as exc:
        raise _error(HTTPStatus.FORBIDDEN, str(exc)) from exc
    except ValidationError as exc:
        raise _error(HTTPStatus.BAD_REQUEST, str(exc)) from exc


@router.get("/options")
async def role_options_endpoint(
    tenant_id: str = Query(..., min_length=1), authorization: Optional[str] = Header(None)
) -> JSONResponse:
    try:
        _, actor_tenant, roles = _actor(authorization)
        options = get_role_options(roles, tenant_id, actor_tenant)
        return JSONResponse(status_code=HTTPStatus.OK, content={"message": "Success", "data": options})
    except ForbiddenError as exc:
        raise _error(HTTPStatus.FORBIDDEN, str(exc)) from exc


@router.get("/{role_id}")
async def role_detail_endpoint(
    role_id: str,
    tenant_id: str = Query(..., min_length=1),
    authorization: Optional[str] = Header(None),
) -> JSONResponse:
    try:
        _, actor_tenant, roles = _actor(authorization)
        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={"message": "Success", "data": get_role_detail(roles, role_id, tenant_id, actor_tenant)},
        )
    except NotFoundException as exc:
        raise _error(HTTPStatus.NOT_FOUND, str(exc)) from exc
    except ForbiddenError as exc:
        raise _error(HTTPStatus.FORBIDDEN, str(exc)) from exc


@router.get("/{role_id}/users")
async def role_users_endpoint(
    role_id: str,
    tenant_id: str = Query(..., min_length=1),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    search: Optional[str] = None,
    group_ids: Optional[list[int]] = Query(None),
    authorization: Optional[str] = Header(None),
) -> JSONResponse:
    try:
        _, actor_tenant, roles = _actor(authorization)
        result = list_role_members(roles, role_id, tenant_id, actor_tenant, page, page_size, search, group_ids)
        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={
                "message": "Success",
                "data": result["users"],
                "total": result["total"],
                "pagination": {
                    "page": page,
                    "page_size": page_size,
                    "total_pages": (result["total"] + page_size - 1) // page_size,
                },
            },
        )
    except NotFoundException as exc:
        raise _error(HTTPStatus.NOT_FOUND, str(exc)) from exc
    except ForbiddenError as exc:
        raise _error(HTTPStatus.FORBIDDEN, str(exc)) from exc


@router.post("/{role_id}/users")
async def bind_role_users_endpoint(
    role_id: str,
    request: RoleUserBindingRequest,
    authorization: Optional[str] = Header(None),
) -> JSONResponse:
    try:
        actor_id, actor_tenant, roles = _actor(authorization)
        result = bind_role_users(
            roles,
            role_id,
            request.tenant_id,
            actor_id,
            actor_tenant,
            request.user_ids,
        )
        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={"message": "Success", "data": result},
        )
    except NotFoundException as exc:
        raise _error(HTTPStatus.NOT_FOUND, str(exc)) from exc
    except ForbiddenError as exc:
        raise _error(HTTPStatus.FORBIDDEN, str(exc)) from exc
    except ValidationError as exc:
        raise _error(HTTPStatus.BAD_REQUEST, str(exc)) from exc


@router.delete("/{role_id}/users/{user_id}")
async def unbind_role_user_endpoint(
    role_id: str,
    user_id: str,
    tenant_id: str = Query(..., min_length=1),
    authorization: Optional[str] = Header(None),
) -> JSONResponse:
    try:
        actor_id, actor_tenant, roles = _actor(authorization)
        result = unbind_role_user(
            roles,
            role_id,
            tenant_id,
            actor_id,
            actor_tenant,
            user_id,
        )
        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={"message": "Success", "data": result},
        )
    except NotFoundException as exc:
        raise _error(HTTPStatus.NOT_FOUND, str(exc)) from exc
    except ForbiddenError as exc:
        raise _error(HTTPStatus.FORBIDDEN, str(exc)) from exc
    except ValidationError as exc:
        raise _error(HTTPStatus.BAD_REQUEST, str(exc)) from exc


@router.post("")
async def create_role_endpoint(
    request: RoleCreateRequest, authorization: Optional[str] = Header(None)
) -> JSONResponse:
    try:
        actor_id, actor_tenant, roles = _actor(authorization)
        data = create_role(
            roles,
            request.tenant_id,
            actor_id,
            actor_tenant,
            role_name=request.role_name,
            description=request.description,
            permissions=request.permissions,
            menus=request.menus,
            hidden_tabs=request.hidden_tabs,
            user_ids=request.user_ids,
        )
        return JSONResponse(status_code=HTTPStatus.CREATED, content={"message": "Role created", "data": data})
    except ForbiddenError as exc:
        raise _error(HTTPStatus.FORBIDDEN, str(exc)) from exc
    except ValidationError as exc:
        raise _error(HTTPStatus.BAD_REQUEST, str(exc)) from exc
    except Exception as exc:
        logger.exception("Failed to create role")
        raise _error(HTTPStatus.INTERNAL_SERVER_ERROR, "Failed to create role") from exc


@router.put("/{role_id}")
async def update_role_endpoint(
    role_id: str, request: RoleUpdateRequest, authorization: Optional[str] = Header(None)
) -> JSONResponse:
    try:
        actor_id, actor_tenant, roles = _actor(authorization)
        data = update_role(
            roles,
            role_id,
            request.tenant_id,
            actor_id,
            actor_tenant,
            role_name=request.role_name,
            description=request.description,
            permissions=request.permissions,
            menus=request.menus,
            hidden_tabs=request.hidden_tabs,
        )
        return JSONResponse(status_code=HTTPStatus.OK, content={"message": "Role updated", "data": data})
    except NotFoundException as exc:
        raise _error(HTTPStatus.NOT_FOUND, str(exc)) from exc
    except ForbiddenError as exc:
        raise _error(HTTPStatus.FORBIDDEN, str(exc)) from exc
    except ValidationError as exc:
        raise _error(HTTPStatus.BAD_REQUEST, str(exc)) from exc
    except Exception as exc:
        logger.exception("Failed to update role %s", role_id)
        raise _error(HTTPStatus.INTERNAL_SERVER_ERROR, "Failed to update role") from exc


@router.delete("/{role_id}")
async def delete_role_endpoint(
    role_id: str,
    tenant_id: str = Query(..., min_length=1),
    authorization: Optional[str] = Header(None),
) -> JSONResponse:
    try:
        actor_id, actor_tenant, roles = _actor(authorization)
        delete_role(roles, role_id, tenant_id, actor_id, actor_tenant)
        return JSONResponse(status_code=HTTPStatus.OK, content={"message": "Role deleted", "data": {"role_id": role_id}})
    except NotFoundException as exc:
        raise _error(HTTPStatus.NOT_FOUND, str(exc)) from exc
    except ForbiddenError as exc:
        raise _error(HTTPStatus.FORBIDDEN, str(exc)) from exc
    except ValidationError as exc:
        raise _error(HTTPStatus.BAD_REQUEST, str(exc)) from exc
    except Exception as exc:
        logger.exception("Failed to delete role %s", role_id)
        raise _error(HTTPStatus.INTERNAL_SERVER_ERROR, "Failed to delete role") from exc
