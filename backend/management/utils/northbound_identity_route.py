# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Map northbound account management failures to safe, non-cacheable HTTP responses."""

import logging

from fastapi import HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

from agentos.errors import RuntimeServiceTimeoutError, RuntimeServiceUnavailableError
from contracts.errors.codes import ERROR_CODE_HTTP_STATUS
from contracts.errors.domain import domain_error_body
from contracts.errors.exceptions import (
    AccountConflictError, AppException, RoleAssignmentConflict, TenantResourceLimitError,
)
from management.services.identity import managed_deletion
from management.services.identity.user_import_cache import ImportBatchError
from management.services.identity.user_import_workbook import ImportWorkbookError
from web.server.request_context import get_request_id

logger = logging.getLogger(__name__)

_BATCH_ERRORS = {
    "batch_unavailable": 404,
    "batch_capacity": 503,
    "no_problem_rows": 409,
    "last_admin": 409,
    "admin_limit": 409,
    "preview_has_problems": 409,
    "preview_changed": 409,
}
_WORKBOOK_ERRORS = {
    "workbook_size": 413,
    "workbook_invalid": 400,
    "workbook_headers": 400,
    "workbook_row_limit": 400,
    "workbook_empty": 400,
}


def _import_failure(exc, public_errors):
    # Only return codes from the public contract, never the exception text.
    for code, status in public_errors.items():
        if exc.args == (code,):
            return status, code
    return 500, "INTERNAL_ERROR"


def _failure(exc, request):
    request_id = get_request_id(request)
    details = None
    if isinstance(exc, ImportBatchError):
        status, code = _import_failure(exc, _BATCH_ERRORS)
    elif isinstance(exc, ImportWorkbookError):
        status, code = _import_failure(exc, _WORKBOOK_ERRORS)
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
