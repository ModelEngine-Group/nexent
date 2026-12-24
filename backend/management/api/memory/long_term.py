# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""HTTP API for versioned tenant and user Markdown long-term memory."""

from http import HTTPStatus
from typing import Literal, Optional

from fastapi import APIRouter, Header, HTTPException, Query, Response

from contracts.conversation.memory import (
    ActivateVersionRequest,
    CreateVersionRequest,
    PublishLongTermMemoryDraftRequest,
    SaveLongTermMemoryDraftRequest,
)
from permission.authentication.session import get_current_user_id
from management.services.memory.access import holds_tenant_memory_point
from management.services.memory.long_term import (
    LongTermMemoryConflict,
    LongTermMemoryError,
    get_memory_long_term_service,
)

router = APIRouter(prefix="/memory/long-term", tags=["long-term-memory"])
Scope = Literal["tenant", "user"]


def _authorize_mutation(scope: Scope, user_id: str) -> None:
    if scope == "tenant":
        if not holds_tenant_memory_point(user_id, "edit"):
            raise HTTPException(
                HTTPStatus.FORBIDDEN,
                "Tenant memory mutation requires the mem.tenant:edit permission",
            )


def _authorize_read(scope: Scope, user_id: str) -> None:
    """Tenant long-term memory is tenant data: reading it needs the view grant.

    The user scope stays personal and readable by its owner.
    """
    if scope == "tenant":
        if not holds_tenant_memory_point(user_id, "view"):
            raise HTTPException(
                HTTPStatus.FORBIDDEN,
                "Tenant memory read requires the mem.tenant:view permission",
            )


@router.get("/{scope}/draft")
def get_draft(scope: Scope, response: Response, authorization: Optional[str] = Header(None)):
    response.headers["Cache-Control"] = "no-store"
    user_id, tenant_id = get_current_user_id(authorization)
    if scope == "tenant":
        if not holds_tenant_memory_point(user_id, "edit"):
            return None
    return get_memory_long_term_service().get_draft(tenant_id, user_id, scope)


@router.put("/{scope}/draft")
def save_draft(scope: Scope, payload: SaveLongTermMemoryDraftRequest, authorization: Optional[str] = Header(None)):
    user_id, tenant_id = get_current_user_id(authorization)
    _authorize_mutation(scope, user_id)
    try:
        return get_memory_long_term_service().save_draft(
            tenant_id, user_id, scope, payload.content, payload.expected_revision, payload.parent_version_id,
        )
    except LongTermMemoryConflict as exc:
        raise HTTPException(HTTPStatus.CONFLICT, str(exc)) from exc
    except LongTermMemoryError as exc:
        raise HTTPException(HTTPStatus.UNPROCESSABLE_ENTITY, str(exc)) from exc


@router.post("/{scope}/draft/publish", status_code=HTTPStatus.CREATED)
def publish_draft(scope: Scope, payload: PublishLongTermMemoryDraftRequest, authorization: Optional[str] = Header(None)):
    user_id, tenant_id = get_current_user_id(authorization)
    _authorize_mutation(scope, user_id)
    try:
        return get_memory_long_term_service().publish_draft(
            tenant_id, user_id, scope, payload.revision, payload.expected_active_version_id,
        )
    except LongTermMemoryConflict as exc:
        raise HTTPException(HTTPStatus.CONFLICT, str(exc)) from exc


@router.get("/{scope}")
def get_active(scope: Scope, response: Response, authorization: Optional[str] = Header(None)):
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    user_id, tenant_id = get_current_user_id(authorization)
    _authorize_read(scope, user_id)
    value = get_memory_long_term_service().get_active(tenant_id, user_id, scope)
    return {"empty": value is None, "version": value}


@router.get("/{scope}/versions")
def list_versions(
    scope: Scope,
    response: Response,
    authorization: Optional[str] = Header(None),
    limit: int = Query(100, ge=1, le=500),
):
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    user_id, tenant_id = get_current_user_id(authorization)
    _authorize_read(scope, user_id)
    items = get_memory_long_term_service().list_versions(tenant_id, user_id, scope, limit)
    return {"items": items, "count": len(items)}


@router.get("/{scope}/versions/{version_id}")
def get_version(scope: Scope, version_id: int, response: Response, authorization: Optional[str] = Header(None)):
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    user_id, tenant_id = get_current_user_id(authorization)
    _authorize_read(scope, user_id)
    value = get_memory_long_term_service().get_version(tenant_id, user_id, scope, version_id)
    if value is None:
        raise HTTPException(HTTPStatus.NOT_FOUND, "Version not found")
    return value


@router.post("/{scope}/versions", status_code=HTTPStatus.CREATED)
def create_version(scope: Scope, payload: CreateVersionRequest, authorization: Optional[str] = Header(None)):
    user_id, tenant_id = get_current_user_id(authorization)
    _authorize_mutation(scope, user_id)
    try:
        return get_memory_long_term_service().create_manual(
            tenant_id, user_id, scope, payload.content, payload.expected_active_version_id
        )
    except LongTermMemoryConflict as exc:
        raise HTTPException(HTTPStatus.CONFLICT, str(exc)) from exc
    except LongTermMemoryError as exc:
        raise HTTPException(HTTPStatus.UNPROCESSABLE_ENTITY, str(exc)) from exc


@router.post("/{scope}/versions/{version_id}/activate")
def activate_version(
    scope: Scope, version_id: int, payload: ActivateVersionRequest, authorization: Optional[str] = Header(None)
):
    user_id, tenant_id = get_current_user_id(authorization)
    _authorize_mutation(scope, user_id)
    try:
        value = get_memory_long_term_service().activate(
            tenant_id, user_id, scope, version_id, payload.expected_active_version_id
        )
    except LongTermMemoryConflict as exc:
        raise HTTPException(HTTPStatus.CONFLICT, str(exc)) from exc
    if value is None:
        raise HTTPException(HTTPStatus.NOT_FOUND, "Version not found")
    return value
