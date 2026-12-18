# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Annotation schema management + annotation data API."""

from contracts.evaluation.requests import BatchUpsertRequest, CreateSchemaRequest
import logging
from http import HTTPStatus
from typing import Any

from fastapi import APIRouter, Body, Header, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException, UnauthorizedError
from management.services.evaluation.annotations import TenantAnnotations
from permission.authentication.session import get_current_user_id


logger = logging.getLogger("evaluation_annotation_app")


def _ok(data=None):
    """Standard success response."""
    return JSONResponse(status_code=HTTPStatus.OK, content={"message": "Success", "data": data})


router = APIRouter(prefix="/evaluation-annotations")


# ══════════════════════════════════════════════════════════════════════
# Schema endpoints
# ══════════════════════════════════════════════════════════════════════


@router.get("/schemas")
async def list_schemas_api(authorization: str | None = Header(None)):
    try:
        _, tenant_id = get_current_user_id(authorization)
        data = TenantAnnotations(tenant_id).schemas()
        return _ok(data)
    except AppException:
        raise
    except UnauthorizedError:
        raise AppException(ErrorCode.COMMON_UNAUTHORIZED, "Authentication required")
    except Exception as exc:
        logger.exception("List schemas error: %r", exc)
        raise AppException(ErrorCode.SYSTEM_INTERNAL_ERROR, "Failed to list schemas")


@router.post("/schemas")
async def create_schema_api(
    payload: CreateSchemaRequest,
    authorization: str | None = Header(None),
):
    try:
        user_id, tenant_id = get_current_user_id(authorization)
        data = TenantAnnotations(tenant_id).create_schema(user_id, payload)
        return _ok(data)
    except UnauthorizedError:
        raise AppException(ErrorCode.COMMON_UNAUTHORIZED, "Authentication required")
    except AppException:
        raise
    except Exception as exc:
        logger.exception("Create schema error: %r", exc)
        raise AppException(ErrorCode.SYSTEM_INTERNAL_ERROR, "Failed to create schema")


@router.put("/schemas/{schema_id}")
async def update_schema_api(
    schema_id: int,
    authorization: str | None = Header(None),
    name: str | None = Body(None),
    description: str | None = Body(None),
    options: list[dict[str, Any]] | None = Body(None),
):
    try:
        _, tenant_id = get_current_user_id(authorization)
        data = TenantAnnotations(tenant_id).update_schema(schema_id, name=name, description=description, options=options)
        return _ok(data)
    except UnauthorizedError:
        raise AppException(ErrorCode.COMMON_UNAUTHORIZED, "Authentication required")
    except AppException:
        raise
    except Exception as exc:
        logger.exception("Update schema error: %r", exc)
        raise AppException(ErrorCode.SYSTEM_INTERNAL_ERROR, "Failed to update schema")


@router.delete("/schemas/{schema_id}")
async def delete_schema_api(
    schema_id: int,
    authorization: str | None = Header(None),
):
    try:
        _, tenant_id = get_current_user_id(authorization)
        TenantAnnotations(tenant_id).delete_schema(schema_id)
        return _ok()
    except UnauthorizedError:
        raise AppException(ErrorCode.COMMON_UNAUTHORIZED, "Authentication required")
    except AppException:
        raise
    except Exception as exc:
        logger.exception("Delete schema error: %r", exc)
        raise AppException(ErrorCode.SYSTEM_INTERNAL_ERROR, "Failed to delete schema")


# ══════════════════════════════════════════════════════════════════════
# Annotation data endpoints
# ══════════════════════════════════════════════════════════════════════


@router.get("/{agent_evaluation_id}/annotations")
async def get_annotations_api(
    agent_evaluation_id: int,
    authorization: str | None = Header(None),
):
    try:
        _, tenant_id = get_current_user_id(authorization)
        data = TenantAnnotations(tenant_id).annotations(agent_evaluation_id)
        return _ok(data)
    except UnauthorizedError:
        raise AppException(ErrorCode.COMMON_UNAUTHORIZED, "Authentication required")
    except AppException:
        raise
    except Exception as exc:
        logger.exception("Get annotations error: %r", exc)
        raise AppException(ErrorCode.SYSTEM_INTERNAL_ERROR, "Failed to get annotations")


@router.put("/{agent_evaluation_id}/annotations")
async def batch_upsert_annotations_api(
    agent_evaluation_id: int,
    payload: BatchUpsertRequest,
    authorization: str | None = Header(None),
):
    try:
        user_id, tenant_id = get_current_user_id(authorization)
        TenantAnnotations(tenant_id).save_annotations(user_id, payload)
        return _ok()
    except UnauthorizedError:
        raise AppException(ErrorCode.COMMON_UNAUTHORIZED, "Authentication required")
    except AppException:
        raise
    except Exception as exc:
        logger.exception("Upsert annotations error: %r", exc)
        raise AppException(ErrorCode.SYSTEM_INTERNAL_ERROR, "Failed to save annotations")


@router.delete("/{agent_evaluation_id}/annotations")
async def delete_annotations_api(
    agent_evaluation_id: int,
    schema_id: int = Query(..., description="Schema id whose annotations should be deleted"),
    authorization: str | None = Header(None),
):
    """Delete all annotations for a single schema within one evaluation run.

    Called when a user disables a label that already has annotation data, so
    that the data is cleaned up instead of silently lingering (and reappearing
    if the label is re-enabled later).
    """
    try:
        _, tenant_id = get_current_user_id(authorization)
        return _ok(TenantAnnotations(tenant_id).clear_schema(agent_evaluation_id, schema_id))
    except UnauthorizedError:
        raise AppException(ErrorCode.COMMON_UNAUTHORIZED, "Authentication required")
    except AppException:
        raise
    except Exception as exc:
        logger.exception("Delete annotations error: %r", exc)
        raise AppException(ErrorCode.SYSTEM_INTERNAL_ERROR, "Failed to delete annotations")


@router.get("/{agent_evaluation_id}/annotation-stats")
async def get_annotation_stats_api(
    agent_evaluation_id: int,
    schema_id: int = Query(...),
    authorization: str | None = Header(None),
):
    try:
        _, tenant_id = get_current_user_id(authorization)
        data = TenantAnnotations(tenant_id).annotation_stats(agent_evaluation_id, schema_id)
        return _ok(data)
    except UnauthorizedError:
        raise AppException(ErrorCode.COMMON_UNAUTHORIZED, "Authentication required")
    except AppException:
        raise
    except Exception as exc:
        logger.exception("Get annotation stats error: %r", exc)
        raise AppException(ErrorCode.SYSTEM_INTERNAL_ERROR, "Failed to get annotation stats")
