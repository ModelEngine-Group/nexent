# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from http import HTTPStatus

from fastapi import HTTPException

from contracts.constants.constants import PERMISSION_EDIT
from management.services.knowledge_base.permission import CREATOR_PERMISSION, require_knowledge_base_permission
from management.services.knowledge_base.service import ElasticSearchService


def require_knowledge_base_edit_permission(index_name: str, user_id: str, tenant_id: str) -> None:
    try:
        ElasticSearchService.require_knowledge_base_edit_permission(
            index_name=index_name,
            user_id=user_id,
            tenant_id=tenant_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(exc))
    except PermissionError as exc:
        raise HTTPException(status_code=HTTPStatus.FORBIDDEN, detail=str(exc))


def require_knowledge_base_read_permission(index_name: str, user_id: str, tenant_id: str) -> None:
    """FastAPI adapter: raise 404 if KB is missing, 403 if the user cannot read it."""
    try:
        ElasticSearchService.require_knowledge_base_read_permission(
            index_name=index_name,
            user_id=user_id,
            tenant_id=tenant_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(exc))
    except PermissionError as exc:
        raise HTTPException(status_code=HTTPStatus.FORBIDDEN, detail=str(exc))


def require_knowledge_base_delete_permission(index_name: str, user_id: str, tenant_id: str) -> None:
    try:
        require_knowledge_base_permission(
            index_name, user_id, tenant_id, accepted_permissions={PERMISSION_EDIT, CREATOR_PERMISSION},
            error_message="No permission to modify this knowledge base", write_permission="kb:delete",
        )
    except ValueError as exc:
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(exc))
    except PermissionError as exc:
        raise HTTPException(status_code=HTTPStatus.FORBIDDEN, detail=str(exc))
