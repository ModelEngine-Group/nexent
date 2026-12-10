# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Shared error responses for the northbound gates.

Domain failures use the append-only registry in ``contracts.errors.domain`` so
the status and code stay identical across gates. AIDP upstream failures share
one 404/502 projection: a missing upstream resource keeps its 404 meaning, and
every other upstream failure becomes the gate's 502 without leaking the AIDP
error body or credentials.
"""

from typing import Optional

from fastapi import Request
from fastapi.responses import JSONResponse

from contracts.errors.domain import domain_error_body
from contracts.errors.exceptions import AppException, NotFoundException
from management.utils.request_context import get_request_id


def northbound_error_response(exc: Exception, request: Request) -> JSONResponse:
    """Translate a domain exception into the three-field northbound error body."""
    body = domain_error_body(exc, get_request_id(request))
    if body is not None:
        return JSONResponse(status_code=body["status"], content=body)
    return JSONResponse(
        status_code=500,
        content={
            "code": "INTERNAL_ERROR",
            "message": "Internal server error",
            "status": 500,
            "requestId": get_request_id(request),
        },
    )


def northbound_aidp_error_response(
    exc: Exception,
    request: Request,
    *,
    not_found_message: str,
    failure_message: str,
) -> JSONResponse:
    """Project an AIDP upstream failure into the gate contract.

    ``get_aidp_image_impl`` keeps AIDP's HTTP status in ``AppException.details``
    so a genuine upstream 404 can stay 404. Connection failures have no
    upstream status and fall through to 502, like every other upstream error.
    """
    upstream_status: Optional[int] = None
    if isinstance(exc, AppException):
        upstream_status = (exc.details or {}).get("upstream_status")
    if upstream_status == 404:
        return northbound_error_response(NotFoundException(not_found_message), request)
    return JSONResponse(
        status_code=502,
        content={
            "code": "AIDP_UPSTREAM_ERROR",
            "message": failure_message,
            "status": 502,
            "requestId": get_request_id(request),
        },
    )
