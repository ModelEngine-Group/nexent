# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
from contracts.evaluation import BatchDeleteRequest, GenerateCasesRequest, UpdateCaseRequest
from contracts.reply_trace import TraceImport, TracePreview
from contracts.constants.constants import CASE_ANSWER_MAX_LEN, CASE_QUERY_MAX_LEN, MAX_EVALUATION_SETS, SET_NAME_MAX_LEN, SET_NAME_MIN_LEN
from contracts.errors.exceptions import AppException, UnauthorizedError
import io
import logging
from http import HTTPStatus
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Body, File, Form, Header, Query, UploadFile
from fastapi.responses import JSONResponse, StreamingResponse
from nexent.core.concurrency import ManagedTaskSpec
from pydantic import BaseModel, Field

from infrastructure.system_configuration.runtime import get_config_snapshot
from contracts.errors.codes import ErrorCode
from contracts.constants.constants import CASE_ANSWER_MAX_LEN, CASE_QUERY_MAX_LEN, MAX_EVALUATION_SETS, SET_NAME_MAX_LEN, SET_NAME_MIN_LEN
from contracts.errors.exceptions import AppException, UnauthorizedError
from management.services.evaluation.sets import (
    _generate_cases_async,
    _update_generation_status,
    add_evaluation_set_case_impl,
    batch_delete_evaluation_set_cases_impl,
    count_active_runs_using_set,
    count_evaluation_sets_impl,
    create_empty_evaluation_set,
    create_evaluation_set_from_cases,
    delete_evaluation_set_case_impl,
    delete_evaluation_set_impl,
    export_evaluation_set_impl,
    get_evaluation_set_impl,
    list_evaluation_set_cases_impl,
    list_evaluation_sets_impl,
    update_evaluation_set_case_impl,
)
from management.thread_management import config_thread_manager
from management.services.permission.identity.session import get_current_user_id
from management.services.evaluation.spreadsheet import (
    build_evaluation_set_excel_template_bytes,
    parse_evaluation_cases_from_excel,
)


logger = logging.getLogger(__name__)


def _ok(data=None):
    """Standard success response."""
    return JSONResponse(status_code=HTTPStatus.OK, content={"message": "Success", "data": data})


router = APIRouter(prefix="/evaluation-sets")

# ── Pydantic models ─────────────────────────────────────────────────


def _validate_evaluation_set_file_size(raw: bytes, filename: str | None) -> None:
    """Reject an evaluation-set file before parsing when it exceeds the limit."""
    actual_bytes = len(raw)
    limit_mb = get_config_snapshot().get("MAX_EVALUATION_SET_FILE_SIZE_MB")
    limit_bytes = limit_mb * 1024 * 1024
    if actual_bytes <= limit_bytes:
        return

    raise AppException(
        ErrorCode.FILE_TOO_LARGE,
        f"Evaluation set file exceeds the maximum size of {limit_mb} MB",
        details={
            "resource": "evaluation_set_file",
            "filename": filename or "unknown",
            "limit_mb": limit_mb,
            "limit_bytes": limit_bytes,
            "actual_bytes": actual_bytes,
        },
    )


# ── Endpoints ───────────────────────────────────────────────────────


@router.post("/trace-preview")
async def preview_from_trace(request: TracePreview, authorization: str | None = Header(None)):
    from management.services.evaluation.trace_cases import preview_cases

    user_id, tenant_id = get_current_user_id(authorization)
    return await config_thread_manager.run(
        "control-io", ManagedTaskSpec(task_name="trace-preview", owner=__name__),
        preview_cases, request, user_id, tenant_id,
    )


@router.post("/trace-import")
async def import_from_trace(request: TraceImport, authorization: str | None = Header(None)):
    from management.services.evaluation.trace_cases import import_cases

    user_id, tenant_id = get_current_user_id(authorization)
    return await config_thread_manager.run(
        "control-io", ManagedTaskSpec(task_name="trace-import", owner=__name__),
        import_cases, request, user_id, tenant_id,
    )


@router.get("")
async def list_evaluation_sets_api(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    authorization: str | None = Header(None),
):
    try:
        _, tenant_id = get_current_user_id(authorization)
        data = list_evaluation_sets_impl(tenant_id=tenant_id, limit=limit, offset=offset)
        return _ok(data)
    except AppException:
        raise
    except Exception as exc:
        logger.exception("List evaluation sets error: %r", exc)
        raise AppException(ErrorCode.SYSTEM_INTERNAL_ERROR, "Failed to list evaluation sets")


@router.post("")
async def create_evaluation_set_api(
    name: str = Body(...),
    description: str | None = Body(None),
    source_filename: str | None = Body(None),
    authorization: str | None = Header(None),
):
    """Create an empty evaluation set.

    Cases are added later via the upload endpoint, the generate-cases-async
    endpoint, or the per-case add/update endpoints.
    """
    try:
        if not name or len(name.strip()) < SET_NAME_MIN_LEN or len(name.strip()) > SET_NAME_MAX_LEN:
            raise AppException(
                ErrorCode.COMMON_VALIDATION_ERROR,
                f"Evaluation set name must be {SET_NAME_MIN_LEN}-{SET_NAME_MAX_LEN} characters",
            )
        user_id, tenant_id = get_current_user_id(authorization)
        existing = count_evaluation_sets_impl(tenant_id=tenant_id)
        if existing >= MAX_EVALUATION_SETS:
            raise AppException(
                ErrorCode.COMMON_RATE_LIMIT_EXCEEDED,
                f"Evaluation set limit reached: {MAX_EVALUATION_SETS}",
            )
        meta = create_empty_evaluation_set(
            tenant_id=tenant_id,
            name=name.strip(),
            description=description,
            source_filename=source_filename,
            created_by=user_id,
        )
        return _ok(meta)
    except AppException:
        raise
    except UnauthorizedError:
        raise AppException(ErrorCode.COMMON_UNAUTHORIZED, "Authentication required")
    except Exception as exc:
        logger.exception("Create evaluation set error: %r", exc)
        raise AppException(ErrorCode.SYSTEM_INTERNAL_ERROR, "Failed to create evaluation set")


@router.post("/upload")
async def upload_evaluation_set_api(
    name: str = Form(...),
    description: str | None = Form(None),
    files: list[UploadFile] = File(...),
    authorization: str | None = Header(None),
):
    """Upload one or more .xlsx / .xls files and create an evaluation set
    from the parsed cases.  Other file types are rejected.
    """
    try:
        user_id, tenant_id = get_current_user_id(authorization)
        if not files:
            raise AppException(ErrorCode.COMMON_VALIDATION_ERROR, "At least one file is required")

        all_cases: list[dict[str, Any]] = []
        source_filenames: list[str] = []

        for file in files:
            raw = await file.read()
            filename = file.filename or ""
            lower = filename.lower()
            if not lower.endswith((".xlsx", ".xls")):
                raise AppException(
                    ErrorCode.COMMON_VALIDATION_ERROR,
                    f"Unsupported file type: {filename}. Only .xlsx and .xls are accepted.",
                )
            _validate_evaluation_set_file_size(raw, filename)
            source_filenames.append(filename)
            cases = parse_evaluation_cases_from_excel(filename=filename, raw=raw)
            all_cases.extend(cases)

        if not all_cases:
            raise AppException(
                ErrorCode.COMMON_VALIDATION_ERROR,
                "No valid cases found in uploaded files",
            )

        meta = create_evaluation_set_from_cases(
            tenant_id=tenant_id,
            name=name,
            description=description,
            source_filename=", ".join(source_filenames),
            cases=all_cases,
            created_by=user_id,
        )
        return _ok(meta)
    except AppException:
        raise

    except Exception as exc:
        logger.exception("Upload evaluation set error: %r", exc)
        raise AppException(ErrorCode.SYSTEM_INTERNAL_ERROR, "Failed to upload evaluation set")


@router.get("/template")
async def download_evaluation_set_template_api():
    data = build_evaluation_set_excel_template_bytes()
    return StreamingResponse(
        io.BytesIO(data),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="evaluation_set_template.xlsx"'},
    )


@router.get("/config")
async def evaluation_set_config_api(
    authorization: str | None = Header(None),
):
    """Return effective evaluation-set upload limits for the web client."""
    get_current_user_id(authorization)
    return _ok({"max_file_size_mb": get_config_snapshot().get("MAX_EVALUATION_SET_FILE_SIZE_MB")})


@router.get("/{evaluation_set_id}")
async def get_evaluation_set_api(
    evaluation_set_id: int,
    authorization: str | None = Header(None),
):
    try:
        _, tenant_id = get_current_user_id(authorization)
        data = get_evaluation_set_impl(evaluation_set_id=evaluation_set_id, tenant_id=tenant_id)
        return _ok(data)
    except AppException:
        raise

    except Exception as exc:
        logger.exception("Get evaluation set error: %r", exc)
        raise AppException(ErrorCode.SYSTEM_INTERNAL_ERROR, "Failed to get evaluation set")


@router.get("/{evaluation_set_id}/export")
async def export_evaluation_set_api(
    evaluation_set_id: int,
    authorization: str | None = Header(None),
):
    """Export an evaluation set as an Excel (.xlsx) file."""
    try:
        _, tenant_id = get_current_user_id(authorization)
        filename, excel_bytes = export_evaluation_set_impl(
            evaluation_set_id=evaluation_set_id,
            tenant_id=tenant_id,
        )
        encoded_filename = quote(filename)
        return StreamingResponse(
            io.BytesIO(excel_bytes),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Content-Disposition": f"attachment; filename*=UTF-8''{encoded_filename}",
            },
        )
    except AppException:
        raise

    except Exception as exc:
        logger.exception("Export evaluation set error: %r", exc)
        raise AppException(ErrorCode.SYSTEM_INTERNAL_ERROR, "Failed to export evaluation set")


@router.get("/{evaluation_set_id}/cases")
async def list_evaluation_set_cases_api(
    evaluation_set_id: int,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    query: str | None = Query(None, description="Fuzzy search on inputs.query"),
    authorization: str | None = Header(None),
):
    try:
        _, tenant_id = get_current_user_id(authorization)
        result = list_evaluation_set_cases_impl(
            evaluation_set_id=evaluation_set_id,
            tenant_id=tenant_id,
            limit=limit,
            offset=offset,
            query=query,
        )
        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={
                "message": "Success",
                "data": result["data"],
                "total": result["total"],
            },
        )
    except AppException:
        raise

    except Exception as exc:
        logger.exception("List evaluation set cases error: %r", exc)
        raise AppException(ErrorCode.SYSTEM_INTERNAL_ERROR, "Failed to list evaluation set cases")


@router.post("/{evaluation_set_id}/cases")
async def add_evaluation_set_case_api(
    evaluation_set_id: int,
    payload: UpdateCaseRequest,
    authorization: str | None = Header(None),
):
    try:
        user_id, tenant_id = get_current_user_id(authorization)
        query_text = str((payload.inputs or {}).get("query", ""))
        answer_text = str((payload.label or {}).get("answer", ""))
        if len(query_text) > CASE_QUERY_MAX_LEN:
            raise AppException(
                ErrorCode.COMMON_VALIDATION_ERROR,
                f"Query exceeds max length: {CASE_QUERY_MAX_LEN}",
            )
        if len(answer_text) > CASE_ANSWER_MAX_LEN:
            raise AppException(
                ErrorCode.COMMON_VALIDATION_ERROR,
                f"Answer exceeds max length: {CASE_ANSWER_MAX_LEN}",
            )
        data = add_evaluation_set_case_impl(
            evaluation_set_id,
            tenant_id,
            payload.inputs,
            payload.label,
            user_id,
            session_id=payload.session_id,
            turn_order=payload.turn_order,
        )
        return _ok(data)
    except AppException:
        raise

    except Exception as exc:
        logger.exception("Add case error: %r", exc)
        raise AppException(ErrorCode.SYSTEM_INTERNAL_ERROR, "Failed to add case")


@router.put("/{evaluation_set_id}/cases/{case_id}")
async def update_evaluation_set_case_api(
    evaluation_set_id: int,
    case_id: int,
    payload: UpdateCaseRequest,
    authorization: str | None = Header(None),
):
    try:
        _, tenant_id = get_current_user_id(authorization)
        updated = update_evaluation_set_case_impl(
            evaluation_set_id,
            case_id,
            tenant_id,
            payload.inputs,
            payload.label,
            session_id=payload.session_id,
            turn_order=payload.turn_order,
        )
        if not updated:
            raise AppException(ErrorCode.COMMON_RESOURCE_NOT_FOUND, "Case not found")
        return _ok()
    except AppException:
        raise

    except Exception as exc:
        logger.exception("Update case error: %r", exc)
        raise AppException(ErrorCode.SYSTEM_INTERNAL_ERROR, "Failed to update case")


@router.delete("/{evaluation_set_id}/cases/{case_id}")
async def delete_evaluation_set_case_api(
    evaluation_set_id: int,
    case_id: int,
    authorization: str | None = Header(None),
):
    try:
        _, tenant_id = get_current_user_id(authorization)
        ok = delete_evaluation_set_case_impl(case_id, tenant_id)
        if not ok:
            raise AppException(ErrorCode.COMMON_RESOURCE_NOT_FOUND, "Case not found")
        return _ok()
    except AppException:
        raise

    except Exception as exc:
        logger.exception("Delete case error: %r", exc)
        raise AppException(ErrorCode.SYSTEM_INTERNAL_ERROR, "Failed to delete case")


@router.post("/{evaluation_set_id}/cases/batch-delete")
async def batch_delete_cases_api(
    evaluation_set_id: int,
    payload: BatchDeleteRequest,
    authorization: str | None = Header(None),
):
    try:
        _, tenant_id = get_current_user_id(authorization)
        deleted = batch_delete_evaluation_set_cases_impl(evaluation_set_id, payload.case_ids, tenant_id)
        return _ok({"deleted": deleted})
    except AppException:
        raise
    except Exception as exc:
        logger.exception("Batch delete cases error: %r", exc)
        raise AppException(ErrorCode.SYSTEM_INTERNAL_ERROR, "Failed to batch delete cases")


@router.delete("/{evaluation_set_id}")
async def delete_evaluation_set_api(
    evaluation_set_id: int,
    authorization: str | None = Header(None),
):
    try:
        user_id, tenant_id = get_current_user_id(authorization)
        delete_evaluation_set_impl(evaluation_set_id, tenant_id, user_id)
        return _ok()
    except AppException:
        raise

    except Exception as exc:
        logger.exception("Delete evaluation set error: %r", exc)
        raise AppException(ErrorCode.SYSTEM_INTERNAL_ERROR, "Failed to delete evaluation set")


def _resolve_target_set(
    payload: GenerateCasesRequest,
    tenant_id: str,
    user_id: str,
) -> tuple[int, bool]:
    """Resolve the target evaluation set ID.

    When ``target_set_id`` is provided, validates the set is not in use.
    Otherwise, creates a new empty set (requires ``set_name``).

    Returns ``(set_id, is_new)``.
    """
    if payload.target_set_id:
        set_id = payload.target_set_id
        n = count_active_runs_using_set(set_id, tenant_id)
        if n > 0:
            raise AppException(
                ErrorCode.AGENT_EVALUATION_SET_IN_USE,
                f"Evaluation set is referenced by {n} active evaluation run(s) and cannot be modified",
            )
        return set_id, False

    if not payload.set_name:
        raise AppException(
            ErrorCode.COMMON_VALIDATION_ERROR,
            "set_name is required when target_set_id is not provided",
        )
    meta = create_empty_evaluation_set(
        tenant_id=tenant_id,
        name=payload.set_name,
        description=payload.set_description,
        source_filename=None,
        created_by=user_id,
    )
    return meta["evaluation_set_id"], True


@router.post("/generate-cases-async")
async def generate_cases_async_api(
    payload: GenerateCasesRequest,
    authorization: str | None = Header(None),
):
    """Start async AI case generation for a new or existing evaluation set."""
    try:
        user_id, tenant_id = get_current_user_id(authorization)

        set_id, is_new = _resolve_target_set(payload, tenant_id, user_id)
        _update_generation_status(set_id, tenant_id, "GENERATING", 0)

        config_thread_manager.submit(
            "evaluation",
            ManagedTaskSpec(
                task_name="evaluation-set-generation",
                owner="config",
            ),
            _generate_cases_async,
            set_id,
            tenant_id,
            user_id,
            payload.description,
            payload.count,
            payload.model_id,
            payload.agent_id,
            is_new,
            payload.knowledge_base_names,
        )
        return _ok({"evaluation_set_id": set_id})
    except AppException:
        raise

    except Exception as exc:
        logger.exception("Generate cases async error: %r", exc)
        raise AppException(ErrorCode.SYSTEM_INTERNAL_ERROR, "Failed to start generation")
