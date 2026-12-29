# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Northbound management of interactive accounts and tenants."""

import logging
from contextlib import contextmanager
from typing import Annotated, Callable, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.routing import APIRoute
from pydantic import StringConstraints
from starlette.concurrency import run_in_threadpool

from agentos.errors import RuntimeServiceTimeoutError, RuntimeServiceUnavailableError
from contracts.access.authentication import AuthenticatedIdentity
from contracts.access.northbound_identity import (
    AccountUpdate, DeleteSelection, GroupId, Identifier, NewTenant, ResetPassword, TenantName,
)
from contracts.errors.codes import ERROR_CODE_HTTP_STATUS
from contracts.errors.domain import domain_error_body
from contracts.errors.exceptions import (
    AccountConflictError, AppException, RoleAssignmentConflict, TenantResourceLimitError,
)
from contracts.integration.exposure import nb_exposed
from management.api.identity.dependency import unified_identity
from management.api.identity.gate_policies import audit_hook, audit_outcome
from management.services.identity import managed_deletion, tenants, user_import
from management.services.identity.custom_roles import get_role_options
from management.services.identity.groups import get_group_tree
from management.services.identity.northbound import Administrator
from management.services.identity.roles import assignable_roles
from management.services.identity.user_import_cache import ImportBatchError
from management.services.identity.user_import_workbook import (
    MAX_WORKBOOK_BYTES, WORKBOOK_TYPE, ImportWorkbookError, write_import_template,
)
from management.services.skill.transfer import get_official_skills_with_status
from web.server.northbound import northbound_envelope
from web.server.request_context import get_request_id

logger = logging.getLogger(__name__)


def _failure(exc, request):
    request_id = get_request_id(request)
    details = None
    if isinstance(exc, ImportBatchError):
        code = str(exc)
        status = {"batch_unavailable": 404, "batch_capacity": 503}.get(code, 409)
    elif isinstance(exc, ImportWorkbookError):
        code = str(exc)
        status = 413 if code == "workbook_size" else 400
    elif isinstance(exc, managed_deletion.UserDeletionRejected):
        status, code, details = 409, "USER_DELETION_REJECTED", {"users": exc.users}
    elif isinstance(exc, managed_deletion.BulkUserOperationBusy):
        status, code = 409, "USER_BULK_OPERATION_RUNNING"
    elif isinstance(exc, AccountConflictError):
        status, code = 409, "ACCOUNT_CONFLICT"
    elif isinstance(exc, RoleAssignmentConflict):
        status, code = 409, "ROLE_ASSIGNMENT_CONFLICT"
    elif isinstance(exc, AppException):
        status, code = ERROR_CODE_HTTP_STATUS.get(exc.error_code, 400), exc.error_code.value
    elif isinstance(exc, RequestValidationError):
        # Never echo invalid password fields or an entire rejected request.
        status, code = 422, "VALIDATION_ERROR"
    elif isinstance(exc, RuntimeServiceUnavailableError):
        status, code = 503, "RUNTIME_UNAVAILABLE"
    elif isinstance(exc, RuntimeServiceTimeoutError):
        status, code = 504, "RUNTIME_TIMEOUT"
    elif isinstance(exc, ValueError) and not isinstance(exc, TenantResourceLimitError):
        status, code = 400, "VALIDATION_ERROR"
    else:
        body = domain_error_body(exc, request_id)
        if body is not None:
            return JSONResponse(body, status_code=body["status"])
        logger.error("Account management failed (%s), request %s", type(exc).__name__, request_id)
        status, code = 500, "INTERNAL_ERROR"
    body = {"code": code, "status": status, "message": code, "requestId": request_id}
    if details is not None:
        body["details"] = details
    return JSONResponse(body, status_code=status)


class IdentityRoute(APIRoute):
    """Protect credentials in both successful responses and validation failures."""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request):
            try:
                response = await handler(request)
            except HTTPException:
                raise
            except Exception as exc:
                response = _failure(exc, request)
            response.headers["Cache-Control"] = "no-store"
            return response

        return handle


nb_identity_router = APIRouter(prefix="/nb/v1", tags=["northbound-identity"], route_class=IdentityRoute)
Principal = Annotated[AuthenticatedIdentity, Depends(unified_identity)]
Tenant = Annotated[Identifier | None, Query()]
Page = Annotated[int, Query(ge=1)]
Size = Annotated[int, Query(ge=1, le=100)]
BatchId = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]


def _ok(request, data):
    return northbound_envelope(data, get_request_id(request))


@contextmanager
def _audited(audit, **target):
    try:
        yield
    except Exception as exc:
        audit(audit_outcome(exc), target)
        raise
    audit("success", target)


@nb_identity_router.get("/users")
@nb_exposed("users.list")
def list_users(
    request: Request, ctx: Principal, tenant_id: Tenant = None, page: Page = 1, page_size: Size = 20,
    search: Annotated[str | None, Query(max_length=200)] = None,
    roles: Annotated[list[Identifier] | None, Query(max_length=100)] = None,
    group_ids: Annotated[list[GroupId] | None, Query(max_length=500)] = None,
    sort_by: Literal["created_at"] = "created_at",
    sort_order: Literal["asc", "desc"] = "desc",
):
    return _ok(request, Administrator.resolve(ctx).list_users(
        tenant_id, page=page, page_size=page_size, search=search, roles=roles, group_ids=group_ids,
        sort_by=sort_by, sort_order=sort_order,
    ))


@nb_identity_router.get("/roles/options")
@nb_exposed("roles.options")
def role_options(request: Request, ctx: Principal, tenant_id: Tenant = None):
    admin = Administrator.resolve(ctx)
    return _ok(request, get_role_options(admin.roles, admin.scope(tenant_id), admin.home))


@nb_identity_router.get("/users/{user_id}/assignable-roles")
@nb_exposed("users.assignable_roles")
def available_roles(request: Request, ctx: Principal, user_id: Identifier):
    admin = Administrator.resolve(ctx)
    return _ok(request, assignable_roles(admin.user_id, user_id))


@nb_identity_router.get("/groups/tree")
@nb_exposed("groups.tree")
def groups(request: Request, ctx: Principal, tenant_id: Tenant = None):
    return _ok(request, get_group_tree(Administrator.resolve(ctx).scope(tenant_id)))


@nb_identity_router.put("/users/{user_id}")
@nb_exposed("users.update", audit=True)
def update_user(
    request: Request, ctx: Principal, user_id: Identifier, payload: AccountUpdate,
    audit: Callable = Depends(audit_hook("users.update")),
):
    with _audited(audit, user_id=user_id):
        return _ok(request, Administrator.resolve(ctx).update(user_id, payload))


@nb_identity_router.post("/users/{user_id}/password-reset")
@nb_exposed("users.password_reset", audit=True)
def reset_password(
    request: Request, ctx: Principal, user_id: Identifier, payload: ResetPassword,
    audit: Callable = Depends(audit_hook("users.password_reset")),
):
    with _audited(audit, user_id=user_id):
        return _ok(request, Administrator.resolve(ctx).reset(user_id, ctx.token_id, payload))


@nb_identity_router.post("/users/batch-delete/preview")
@nb_exposed("users.deletion_preview")
def preview_deletion(request: Request, ctx: Principal, payload: DeleteSelection):
    admin = Administrator.resolve(ctx)
    return _ok(request, managed_deletion.preview_managed_deletion(
        admin.user_id, admin.scope(payload.tenant_id), payload.user_ids,
    ))


@nb_identity_router.post("/users/batch-delete")
@nb_exposed("users.batch_delete", audit=True)
async def delete_users(
    request: Request, ctx: Principal, payload: DeleteSelection,
    audit: Callable = Depends(audit_hook("users.batch_delete")),
):
    with _audited(audit, tenant_id=payload.tenant_id, count=len(set(payload.user_ids))):
        admin = await run_in_threadpool(Administrator.resolve, ctx)
        count = await managed_deletion.delete_managed_users(
            admin.user_id, admin.scope(payload.tenant_id), payload.user_ids,
        )
        return _ok(request, {"deleted_count": count})


def _owner(ctx, tenant_id):
    admin = Administrator.resolve(ctx)
    return user_import.authorize_import(admin.user_id, admin.scope(tenant_id))


def _xlsx(content, name):
    return Response(content, media_type=WORKBOOK_TYPE, headers={
        "Content-Disposition": f'attachment; filename="user-import-{name}.xlsx"',
    })


@nb_identity_router.get("/users/import/template")
@nb_exposed("users.import.template")
def import_template(ctx: Principal, tenant_id: Tenant = None):
    _owner(ctx, tenant_id)
    return _xlsx(write_import_template(), "template")


@nb_identity_router.post("/users/import/preview")
@nb_exposed("users.import.preview", audit=True)
async def preview_import(
    request: Request, ctx: Principal, tenant_id: Tenant = None,
    audit: Callable = Depends(audit_hook("users.import.preview")),
):
    with _audited(audit, tenant_id=tenant_id or ctx.tenant_id):
        owner = await run_in_threadpool(_owner, ctx, tenant_id)
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > MAX_WORKBOOK_BYTES:
                raise ImportWorkbookError("workbook_size")
            data.extend(chunk)
        result = await run_in_threadpool(user_import.preview_import, owner, bytes(data))
        for row in result["rows"]:
            if row["action"] == "create" and not row["roles"]:
                row["roles"] = "USER"
        return _ok(request, result)


@nb_identity_router.get("/users/import/{batch_id}/problems")
@nb_exposed("users.import.problems")
def import_problems(ctx: Principal, batch_id: BatchId, tenant_id: Tenant = None):
    content = user_import.export_problems(_owner(ctx, tenant_id), batch_id, include_passwords=False)
    return _xlsx(content, "problems")


@nb_identity_router.post("/users/import/{batch_id}/execute")
@nb_exposed("users.import.execute", audit=True)
def execute_import(
    request: Request, ctx: Principal, batch_id: BatchId, tenant_id: Tenant = None,
    audit: Callable = Depends(audit_hook("users.import.execute")),
):
    with _audited(audit, batch_id=batch_id, tenant_id=tenant_id or ctx.tenant_id):
        return _ok(request, user_import.execute_import(_owner(ctx, tenant_id), batch_id))


@nb_identity_router.post("/users/import/{batch_id}/result")
@nb_exposed("users.import.result", audit=True)
def import_result(
    ctx: Principal, batch_id: BatchId, tenant_id: Tenant = None,
    audit: Callable = Depends(audit_hook("users.import.result")),
):
    with _audited(audit, batch_id=batch_id, tenant_id=tenant_id or ctx.tenant_id):
        return _xlsx(user_import.export_result(_owner(ctx, tenant_id), batch_id), "result")


@nb_identity_router.delete("/users/import/{batch_id}", status_code=204)
@nb_exposed("users.import.close", audit=True)
def close_import(
    ctx: Principal, batch_id: BatchId, tenant_id: Tenant = None,
    audit: Callable = Depends(audit_hook("users.import.close")),
):
    with _audited(audit, batch_id=batch_id, tenant_id=tenant_id or ctx.tenant_id):
        user_import.discard_import(_owner(ctx, tenant_id), batch_id)
        return Response(status_code=204)


@nb_identity_router.get("/tenants")
@nb_exposed("tenants.list")
def list_tenants(request: Request, ctx: Principal, page: Page = 1, page_size: Size = 20):
    admin = Administrator.resolve(ctx)
    result = tenants.get_tenants_paginated_for_user(page, page_size, requester_role=admin.roles)
    result["tenants"] = result.pop("data")
    return _ok(request, result)


@nb_identity_router.get("/tenants/{tenant_id}")
@nb_exposed("tenants.detail")
def tenant_detail(request: Request, ctx: Principal, tenant_id: Identifier):
    admin = Administrator.resolve(ctx)
    return _ok(request, tenants.get_tenant_info_for_user(admin.scope(tenant_id), **admin.requester))


@nb_identity_router.get("/skills/official")
@nb_exposed("skills.official")
def official_skills(request: Request, ctx: Principal, tenant_id: Tenant = None):
    admin = Administrator.resolve(ctx)
    admin.require_super_admin()
    return _ok(request, get_official_skills_with_status(tenant_id=tenant_id or admin.home))


@nb_identity_router.post("/tenants", status_code=201)
@nb_exposed("tenants.create", audit=True)
def create_tenant(
    request: Request, ctx: Principal, payload: NewTenant,
    audit: Callable = Depends(audit_hook("tenants.create")),
):
    with _audited(audit, initial_admin=payload.initial_admin is not None):
        return _ok(request, Administrator.resolve(ctx).create_tenant(payload))


@nb_identity_router.put("/tenants/{tenant_id}")
@nb_exposed("tenants.update", audit=True)
def rename_tenant(
    request: Request, ctx: Principal, tenant_id: Identifier, payload: TenantName,
    audit: Callable = Depends(audit_hook("tenants.update")),
):
    with _audited(audit, tenant_id=tenant_id):
        admin = Administrator.resolve(ctx)
        return _ok(request, tenants.update_tenant_info_for_user(
            admin.scope(tenant_id), payload.tenant_name, updated_by=admin.user_id, **admin.requester,
        ))


@nb_identity_router.delete("/tenants/{tenant_id}")
@nb_exposed("tenants.delete", audit=True)
async def delete_tenant(
    request: Request, ctx: Principal, tenant_id: Identifier,
    audit: Callable = Depends(audit_hook("tenants.delete")),
):
    with _audited(audit, tenant_id=tenant_id):
        admin = await run_in_threadpool(Administrator.resolve, ctx)
        admin.require_super_admin()
        await tenants.delete_tenant(admin.scope(tenant_id), deleted_by=admin.user_id)
        return _ok(request, {"tenant_id": tenant_id})
