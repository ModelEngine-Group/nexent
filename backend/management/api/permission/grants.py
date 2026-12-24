# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""HTTP endpoints for resource grant metadata."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query

from contracts.errors.exceptions import AgentNotFoundError, McpNotFoundError, SkillException
from ext_components.aidp.consts.aidp_exceptions import AidpKbNotFoundError, AidpKbPermissionDeniedError
from management.services.knowledge_base.permission import list_knowledge_grants
from management.services.permission.group_grants import list_group_resource_grants
from permission.authentication.session import authenticate
from management.services.permission.resource_grants import (
    list_agent_grants,
    list_aidp_knowledge_grants,
    list_mcp_grants,
    list_model_grants,
    list_skill_grants,
)
from permission.authorization.models import CurrentUser
from permission.authorization.grants import ResourceType, get_grant_config
from permission.authorization.tenant_scope import resolve_tenant_scope
from permission.authorization.rbac import has_permission
from permission.authorization.roles import is_tenant_admin

router = APIRouter(prefix="/grant", tags=["resource grants"], dependencies=[Depends(authenticate)])

# One lister per resource type. Each takes (resource_id, user_id, tenant_id, page, page_size)
# and raises the module's own not-found and permission errors.
_GRANT_LISTERS = {
    ResourceType.KB: list_knowledge_grants,
    ResourceType.AIDP_KB: list_aidp_knowledge_grants,
    ResourceType.AGENT: list_agent_grants,
    ResourceType.MCP: list_mcp_grants,
    ResourceType.SKILL: list_skill_grants,
    ResourceType.MODEL: list_model_grants,
}
_NOT_FOUND_ERRORS = (ValueError, AidpKbNotFoundError, AgentNotFoundError, McpNotFoundError, SkillException)
_DENIED_ERRORS = (PermissionError, AidpKbPermissionDeniedError)


@router.get("/config")
def get_config(resource_type: ResourceType):
    return {"message": "ok", "data": get_grant_config(resource_type)}


@router.get("/list")
def list_grants(
    resource_type: Literal["kb", "aidp_kb", "agent", "mcp", "skill", "model"],
    resource_id: Annotated[str, Query(min_length=1, max_length=128)],
    user: Annotated[CurrentUser, Depends(authenticate)],
    page: Annotated[int | None, Query(ge=1)] = None,
    page_size: Annotated[int | None, Query(ge=1, le=100)] = None,
    tenant_id: Annotated[str | None, Query(min_length=1)] = None,
):
    if (page is None) != (page_size is None):
        raise HTTPException(status_code=422, detail="Provide page and page_size together")
    try:
        tenant = user.tenant_id
        if resource_type == ResourceType.MODEL:
            tenant = resolve_tenant_scope(user, tenant_id)
            if not tenant or not any(has_permission(user.effective_roles, permission, tenant_id=tenant)
                                     for permission in ("model:edit", "model:full_scope", "model:view")):
                raise PermissionError("Cannot read model grants")
        data = _GRANT_LISTERS[resource_type](
            resource_id, user.user_id, tenant, page=page, page_size=page_size,
        )
    except _NOT_FOUND_ERRORS as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except _DENIED_ERRORS as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return {"message": "ok", "data": data}


@router.get("/list_by_group")
def list_grants_by_group(
    group_id: Annotated[int, Query(gt=0)],
    user: Annotated[CurrentUser, Depends(authenticate)],
    tenant_id: Annotated[str | None, Query(min_length=1)] = None,
):
    tenant = resolve_tenant_scope(user, tenant_id)
    if not tenant:
        raise HTTPException(status_code=403, detail="A tenant is required")
    if not is_tenant_admin(user.effective_roles):
        raise HTTPException(status_code=403, detail="Tenant administrator access required")
    try:
        return {"message": "ok", "data": list_group_resource_grants(tenant, group_id)}
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="Group not found") from exc
