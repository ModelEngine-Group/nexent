# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Northbound gate for AIDP knowledge-base image download.

The gate exposes one canonical ``/nb/v1`` path. AIDP serves image chunks through
``ViewImage`` by image file ID; the gate uses the server-side AIDP credentials so
the partner only needs the Nexent northbound API key and knowledge-base READ
permission. Byte responses are envelope-exempt, like the existing file stream
gate.
"""

import logging
import re
from typing import Annotated, Literal

from contracts.authentication import AuthenticatedIdentity
from contracts.constants.environment import AIDP_API_KEY, AIDP_SERVER_URL
from contracts.errors.exceptions import (
    AppException,
    ForbiddenError,
    NotFoundException,
    ValidationError,
)
from contracts.northbound_exposure import nb_exposed
from ext_components.aidp.consts.aidp_exceptions import (
    AidpKbNotFoundError,
    AidpKbPermissionDeniedError,
)
from ext_components.aidp.services.aidp_chunk_service import get_aidp_image_impl
from ext_components.aidp.services.aidp_permission_service import require_permission
from fastapi import APIRouter, Depends, Query, Request
from fastapi import Path as PathParam
from fastapi.responses import JSONResponse, Response
from management.services.permission.identity.dependency import unified_identity
from management.utils.domain_errors import domain_error_body
from management.utils.request_context import get_request_id
from starlette.concurrency import run_in_threadpool

logger = logging.getLogger(__name__)

nb_knowledge_router = APIRouter(prefix="/nb/v1/knowledge-bases", tags=["northbound-gates"])

_AIDP_IMAGE_FILE_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]+\.png$")


def _error_response(exc: Exception, request: Request) -> JSONResponse:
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


@nb_knowledge_router.get("/{kb_id}/images/{image_id}/download")
@nb_exposed("knowledge.image.download")
async def nb_download_knowledge_base_image(
    request: Request,
    kb_id: Annotated[str, PathParam(description="Knowledge base ID")],
    image_id: Annotated[str, PathParam(description="Knowledge-base image identifier")],
    source: Annotated[
        Literal["aidp", "local"],
        Query(description="Image source: aidp or local"),
    ],
    ctx: Annotated[AuthenticatedIdentity, Depends(unified_identity)],
):
    """Download one AIDP image chunk as PNG bytes.

    ``source=aidp`` is implemented; ``source=local`` is reserved for Nexent
    local knowledge bases and currently returns 501.
    """
    if source == "local":
        return JSONResponse(
            status_code=501,
            content={
                "code": "NOT_IMPLEMENTED",
                "message": "Local knowledge base image download is not supported yet",
                "status": 501,
                "requestId": get_request_id(request),
            },
        )
    if not _AIDP_IMAGE_FILE_ID_PATTERN.fullmatch(image_id):
        return _error_response(ValidationError("Invalid AIDP image file id"), request)

    try:
        require_permission(
            kb_id=kb_id,
            user_id=ctx.user_id,
            tenant_id=ctx.tenant_id,
            required="READ",
        )
    except AidpKbNotFoundError:
        return _error_response(NotFoundException("AIDP knowledge base not found"), request)
    except AidpKbPermissionDeniedError:
        return _error_response(ForbiddenError("No read permission for this AIDP knowledge base"), request)

    try:
        content = await run_in_threadpool(
            get_aidp_image_impl,
            AIDP_SERVER_URL,
            AIDP_API_KEY,
            kb_id,
            image_id,
        )
    except AppException as exc:
        upstream_status = (exc.details or {}).get("upstream_status")
        upstream_code = (exc.details or {}).get("upstream_code")
        logger.warning(
            "Northbound AIDP image download failed: kb_id=%s image_id=%s user_id=%s "
            "upstream_status=%s upstream_code=%s",
            kb_id,
            image_id,
            ctx.user_id,
            upstream_status,
            upstream_code,
        )
        if upstream_status == 404:
            return _error_response(NotFoundException("Image not found in the AIDP knowledge base"), request)
        return JSONResponse(
            status_code=502,
            content={
                "code": "AIDP_UPSTREAM_ERROR",
                "message": "Failed to fetch the image from AIDP",
                "status": 502,
                "requestId": get_request_id(request),
            },
        )
    except Exception:
        logger.exception(
            "Northbound AIDP image download failed: kb_id=%s image_id=%s user_id=%s",
            kb_id,
            image_id,
            ctx.user_id,
        )
        return JSONResponse(
            status_code=502,
            content={
                "code": "AIDP_UPSTREAM_ERROR",
                "message": "Failed to fetch the image from AIDP",
                "status": 502,
                "requestId": get_request_id(request),
            },
        )

    return Response(
        content=content,
        media_type="image/png",
        headers={"X-Content-Type-Options": "nosniff"},
    )
