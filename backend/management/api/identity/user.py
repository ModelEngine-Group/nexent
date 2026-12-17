# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""
User management API endpoints
"""

import logging
from http import HTTPStatus
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import StringConstraints
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse, Response

from contracts.constants.constants import SU_ROLES
from contracts.errors.exceptions import (
    AccountConflictError,
    ForbiddenError,
    NotFoundException,
    RoleAssignmentConflict,
    TenantResourceLimitError,
    UnauthorizedError,
    tenant_resource_limit_error_payload,
)
from contracts.identity import (
    ManagedUserSelection,
    PasswordResetProof,
    PasswordResetRequest,
    PasswordResetVerification,
    UserListRequest,
    UserUpdateRequest,
)
from contracts.roles import has_any_role, roles_from_record
from management.services.permission.identity.session import (
    extract_session_id_from_authorization,
    get_current_user_context,
    get_current_user_id,
)
from management.db.identity.user_tenant import get_user_tenant_by_user_id
from management.services.monitor.audit import record_security_event
from management.services.permission.identity.roles import assignable_roles
from management.services.permission.identity.managed_deletion import (
    BulkUserOperationBusy,
    UserDeletionRejected,
    delete_managed_users,
    preview_managed_deletion,
)
from management.services.permission.identity.password_reset import (
    propose_reset_password,
    reset_user_password,
    verify_reset_actor,
)
from management.services.permission.identity.users import get_users_for_requester, update_user_for_requester
from management.services.permission.identity import user_import
from management.services.permission.identity.user_import_cache import ImportBatchError
from management.services.permission.identity.user_import_workbook import (
    MAX_WORKBOOK_BYTES, WORKBOOK_TYPE, ImportWorkbookError, write_import_template,
)
from permissions.role_assignment import check_managed_target

logger = logging.getLogger("user_app")
router = APIRouter(prefix="/users", tags=["users"])


@router.post("/list")
async def get_users_endpoint(
    request: UserListRequest,
    authorization: Optional[str] = Header(None),
) -> JSONResponse:
    """
    Get users belonging to a specific tenant with pagination

    Args:
        request: User list request with tenant_id, optional page, and page_size.
                If page and page_size are not provided, returns all data.

    Returns:
        JSONResponse: List of users in the tenant (paginated or all)
    """
    try:
        _, requester_tenant_id, requester_role = get_current_user_context(authorization)
        filter_kwargs = {
            "search": request.search,
            "roles": request.roles,
            "group_ids": request.group_ids,
        }
        filter_kwargs = {key: value for key, value in filter_kwargs.items() if value}
        if request.search and request.search.strip() and extract_session_id_from_authorization(authorization):
            filter_kwargs["search_cas_username"] = True
        result = get_users_for_requester(
            request.tenant_id,
            request.page,
            request.page_size,
            request.sort_by,
            request.sort_order,
            **filter_kwargs,
            requester_tenant_id=requester_tenant_id,
            requester_role=requester_role,
        )

        # Build response content
        content = {"message": "Users retrieved successfully", "data": result["users"], "total": result["total"]}

        # Add pagination info only if pagination was used
        if request.page is not None and request.page_size is not None:
            content["pagination"] = {
                "page": request.page,
                "page_size": request.page_size,
                "total": result["total"],
                "total_pages": result.get(
                    "total_pages", (result["total"] + request.page_size - 1) // request.page_size
                ),
            }

        return JSONResponse(status_code=HTTPStatus.OK, content=content)
    except UnauthorizedError as exc:
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(exc))
    except ForbiddenError as exc:
        raise HTTPException(status_code=HTTPStatus.FORBIDDEN, detail=str(exc))
    except Exception as exc:
        logger.error(f"Unexpected error retrieving users for tenant {request.tenant_id}: {str(exc)}")
        # Include the actual error message for debugging
        raise HTTPException(
            status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=f"Failed to retrieve users: {str(exc)}"
        )


@router.put("/{user_id}")
async def update_user_endpoint(
    user_id: str, request: UserUpdateRequest, http_request: Request, authorization: Optional[str] = Header(None)
) -> JSONResponse:
    """
    Update user information

    Args:
        user_id: User identifier
        request: User update request containing role
        authorization: Bearer token for authentication

    Returns:
        JSONResponse: Updated user information
    """
    try:
        # Get current user ID from token for access control
        current_user_id, requester_tenant_id, requester_role = get_current_user_context(authorization)

        # Update user
        updated_user = await update_user_for_requester(
            user_id,
            request.model_dump(exclude_unset=True),
            updated_by=current_user_id,
            requester_tenant_id=requester_tenant_id,
            requester_role=requester_role,
        )

        logger.info("User account updated")

        record_security_event(
            "user_update",
            request=http_request,
            user_id=current_user_id,
            tenant_id=requester_tenant_id,
            details={
                "target_user_id": user_id,
                "changes": {key: value for key, value in request.model_dump().items() if value is not None},
            },
        )
        return JSONResponse(
            status_code=HTTPStatus.OK, content={"message": "User updated successfully", "data": updated_user}
        )

    except UnauthorizedError as exc:
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(exc))
    except ForbiddenError as exc:
        raise HTTPException(status_code=HTTPStatus.FORBIDDEN, detail=str(exc))
    except NotFoundException as exc:
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(exc))
    except TenantResourceLimitError as exc:
        logger.warning("User update rejected by resource limit: %s", exc)
        return JSONResponse(
            status_code=HTTPStatus.TOO_MANY_REQUESTS,
            content=tenant_resource_limit_error_payload(exc),
        )
    except RoleAssignmentConflict as exc:
        raise HTTPException(status_code=HTTPStatus.CONFLICT, detail=str(exc))
    except ValueError as exc:
        logger.warning(f"User update validation error for user {user_id}: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(exc))
    except Exception as exc:
        logger.error(f"Unexpected error updating user {user_id}: {str(exc)}")
        # Include the actual error message for debugging
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=f"Failed to update user: {str(exc)}")


def _import_owner(tenant_id: Annotated[str, Query(min_length=1, max_length=100)], authorization: Optional[str] = Header(None)):
    try:
        actor_id, _ = get_current_user_id(authorization)
        return user_import.authorize_import(actor_id, tenant_id)
    except UnauthorizedError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except ForbiddenError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except NotFoundException as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


ImportOwner = Annotated[tuple[str, str], Depends(_import_owner)]
ImportBatchId = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]
_IMPORT_PRIVATE = {"Cache-Control": "no-store"}


def _xlsx(data, filename):
    return Response(data, media_type=WORKBOOK_TYPE, headers={
        **_IMPORT_PRIVATE, "Content-Disposition": f'attachment; filename="{filename}"',
    })


def _import_error(code, status):
    return JSONResponse({"code": code, "message": code}, status_code=status, headers=_IMPORT_PRIVATE)


def _import_batch_error(exc):
    code = str(exc)
    return _import_error(code, {"batch_unavailable": 404, "batch_capacity": 503}.get(code, 409))


@router.get("/import/template")
def download_import_template(owner: ImportOwner):
    return _xlsx(write_import_template(), "user-import-template.xlsx")


@router.post("/import/preview")
async def preview_user_import(request: Request, owner: ImportOwner):
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_WORKBOOK_BYTES:
            return _import_error("workbook_size", 413)
        data.extend(chunk)
    try:
        result = await run_in_threadpool(user_import.preview_import, owner, bytes(data))
        return JSONResponse({"data": result}, headers=_IMPORT_PRIVATE)
    except ImportWorkbookError as exc:
        return _import_error(str(exc), 400)
    except ImportBatchError as exc:
        return _import_batch_error(exc)


@router.get("/import/{batch_id}/problems")
def download_import_problems(batch_id: ImportBatchId, owner: ImportOwner):
    try:
        return _xlsx(user_import.export_problems(owner, batch_id), "user-import-problems.xlsx")
    except ImportBatchError as exc:
        return _import_batch_error(exc)


@router.post("/import/{batch_id}/execute")
def execute_user_import(batch_id: ImportBatchId, owner: ImportOwner):
    try:
        return JSONResponse({"data": user_import.execute_import(owner, batch_id)}, headers=_IMPORT_PRIVATE)
    except ImportBatchError as exc:
        return _import_batch_error(exc)
    except BulkUserOperationBusy:
        return _import_error("USER_BULK_OPERATION_RUNNING", 409)
    except AccountConflictError:
        return _import_error("preview_changed", 409)
    except TenantResourceLimitError as exc:
        return JSONResponse(tenant_resource_limit_error_payload(exc), status_code=429, headers=_IMPORT_PRIVATE)
    except RoleAssignmentConflict:
        return _import_error("preview_changed", 409)
    except ForbiddenError:
        return _import_error("import_forbidden", 403)
    except NotFoundException:
        return _import_error("import_tenant_missing", 404)
    except Exception as exc:
        logger.error("User import transaction failed for tenant %s (%s)", owner[1], type(exc).__name__)
        return _import_error("import_failed", 500)


@router.get("/import/{batch_id}/result")
def download_import_result(batch_id: ImportBatchId, owner: ImportOwner):
    try:
        return _xlsx(user_import.export_result(owner, batch_id), "user-import-result.xlsx")
    except ImportBatchError as exc:
        return _import_batch_error(exc)


@router.delete("/import/{batch_id}", status_code=204)
def close_user_import(batch_id: ImportBatchId, owner: ImportOwner):
    user_import.discard_import(owner, batch_id)
    return Response(status_code=204, headers=_IMPORT_PRIVATE)


def _deletion_conflict(exc: RoleAssignmentConflict) -> JSONResponse:
    if isinstance(exc, UserDeletionRejected):
        code, details = "USER_DELETION_REJECTED", {"users": exc.users}
    elif isinstance(exc, BulkUserOperationBusy):
        code, details = "USER_BULK_OPERATION_RUNNING", None
    else:
        code, details = "USER_LAST_ADMIN", None
    return JSONResponse(status_code=409, content={"code": code, "message": str(exc), "details": details})


@router.post("/batch-delete/preview")
def preview_batch_delete(selection: ManagedUserSelection, authorization: Optional[str] = Header(None)):
    try:
        actor_id, _ = get_current_user_id(authorization)
        return {"data": preview_managed_deletion(actor_id, selection.tenant_id, selection.user_ids)}
    except UnauthorizedError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except ForbiddenError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.post("/batch-delete")
async def batch_delete(selection: ManagedUserSelection, authorization: Optional[str] = Header(None)):
    try:
        actor_id, _ = get_current_user_id(authorization)
        count = await delete_managed_users(actor_id, selection.tenant_id, selection.user_ids)
        return {"data": {"deleted_count": count}}
    except UnauthorizedError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except ForbiddenError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except RoleAssignmentConflict as exc:
        return _deletion_conflict(exc)


def _password_reset_action(authorization, action, user_id, *arguments):
    try:
        actor_id, _ = get_current_user_id(authorization)
        session_id = extract_session_id_from_authorization(authorization)
        return action(actor_id, user_id, session_id, *arguments)
    except UnauthorizedError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except ForbiddenError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except NotFoundException as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{user_id}/password-reset/verify")
def verify_password_reset(
    user_id: str, verification: PasswordResetVerification, authorization: Optional[str] = Header(None),
):
    proof = _password_reset_action(authorization, verify_reset_actor, user_id, verification.password.get_secret_value())
    return JSONResponse({"data": {"proof": proof}}, headers={"Cache-Control": "no-store"})


@router.post("/{user_id}/password-reset/generate")
def generate_reset_password(user_id: str, verification: PasswordResetProof, authorization: Optional[str] = Header(None)):
    password = _password_reset_action(authorization, propose_reset_password, user_id, verification.proof.get_secret_value())
    return JSONResponse({"data": {"password": password}}, headers={"Cache-Control": "no-store"})


@router.post("/{user_id}/password-reset")
def complete_password_reset(user_id: str, reset: PasswordResetRequest, authorization: Optional[str] = Header(None)):
    password = reset.password.get_secret_value()
    _password_reset_action(authorization, reset_user_password, user_id, reset.proof.get_secret_value(), password)
    return JSONResponse({"data": {"password": password}}, headers={"Cache-Control": "no-store"})


@router.delete("/{user_id}")
async def delete_user_endpoint(
    user_id: str, http_request: Request, authorization: Optional[str] = Header(None)
) -> JSONResponse:
    """
    Permanently delete user and all related data.

    This performs complete cleanup including:
    - Soft-delete user-tenant relationship and groups
    - Soft-delete memory configs and conversations
    - Clear user-level memories
    - Permanently delete user from local account store

    Args:
        user_id: User identifier
        authorization: Bearer token for authentication

    Returns:
        JSONResponse: Success status
    """
    try:
        # Get current user ID from token for access control
        current_user_id, operator_tenant_id = get_current_user_id(authorization)

        # Get user tenant ID for cleanup operations
        user_tenant = get_user_tenant_by_user_id(user_id)
        if not user_tenant:
            raise ValueError(f"User {user_id} not found")

        tenant_id = user_tenant["tenant_id"]

        actor = get_user_tenant_by_user_id(current_user_id)
        if not actor:
            raise UnauthorizedError("User not found")
        # Preserve tenant-admin denials. The locked deletion check also covers platform admins.
        if not has_any_role(roles_from_record(actor), SU_ROLES):
            check_managed_target(actor, user_tenant)
        if current_user_id == user_id:
            raise UserDeletionRejected([{
                "user_id": user_id, "email": user_tenant.get("user_email"), "reason": "current_account",
            }])

        await delete_managed_users(current_user_id, tenant_id, [user_id])

        logger.info(f"Permanently deleted user {user_id} by admin {current_user_id}")

        record_security_event(
            "user_delete",
            request=http_request,
            user_id=current_user_id,
            tenant_id=operator_tenant_id,
            details={"target_user_id": user_id, "target_tenant_id": tenant_id},
        )
        return JSONResponse(status_code=HTTPStatus.OK, content={"message": "User deleted successfully"})

    except UnauthorizedError as exc:
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(exc))
    except ForbiddenError as exc:
        raise HTTPException(status_code=HTTPStatus.FORBIDDEN, detail=str(exc))
    except RoleAssignmentConflict as exc:
        return _deletion_conflict(exc)
    except ValueError as exc:
        logger.warning(f"User deletion validation error for user {user_id}: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(exc))
    except Exception as exc:
        logger.error("Unexpected error deleting user %s (%s)", user_id, type(exc).__name__)
        # Include the actual error message for debugging
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Failed to delete user")


@router.get("/{user_id}/assignable_roles")
async def get_assignable_roles_endpoint(user_id: str, authorization: Optional[str] = Header(None)):
    """Return server-derived role choices without trusting client role claims."""
    try:
        actor_id, _ = get_current_user_id(authorization)
        return {"data": assignable_roles(actor_id, user_id)}
    except UnauthorizedError as exc:
        raise HTTPException(status_code=401, detail=str(exc))
    except ForbiddenError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except NotFoundException as exc:
        raise HTTPException(status_code=404, detail=str(exc))
