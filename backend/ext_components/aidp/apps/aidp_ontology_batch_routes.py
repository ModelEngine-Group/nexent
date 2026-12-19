# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Ontology JSON import/export routes."""

from __future__ import annotations

import logging
from http import HTTPStatus
from typing import Annotated, Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from nexent.core.concurrency import run_blocking

from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException
from ext_components.aidp.apps.aidp_mgmt_common import _auth, _credentials
from ext_components.aidp.apps.aidp_ontology_models import (
    OntologyExportRequest,
    OntologyImportRequest,
)
from ext_components.aidp.apps.aidp_ontology_validation import (
    _bad_request,
    _domain_id_path,
    _require_ontology_manager,
)
from ext_components.aidp.services.aidp_client import _aidp_error_fields
from ext_components.aidp.services.aidp_ontology_common import (
    _domain_id_value,
    _get_ontology_path,
    _ontology_request,
)
from ext_components.aidp.services.aidp_ontology_domain_service import (
    get_ontology_domain_impl,
)
from ext_components.aidp.services.aidp_ontology_transform import (
    OntologyImportValidationError,
    async_task_summary,
    build_import_request,
    is_async_task_payload,
    normalize_export_result,
    normalize_import_errors,
    normalize_import_result,
    sanitize_export_filename,
)


logger = logging.getLogger("aidp_ontology_batch_routes")
aidp_ontology_batch_router = APIRouter()


def export_ontology_impl(
    server_url: str,
    api_key: str,
    domain_id: str,
    *,
    include_properties: bool = True,
    include_relations: bool = True,
    kind: str | None = None,
    tenant_id: str | None = None,
) -> Any:
    return _ontology_request(
        server_url,
        api_key,
        "POST",
        f"{_get_ontology_path(tenant_id)}/{_domain_id_value(domain_id)}/batch/export",
        operation="export-ontology",
        json_body={
            "DOMAIN_ID": _domain_id_value(domain_id),
            "INCLUDE_PROPERTIES": bool(include_properties),
            "INCLUDE_RELATIONS": bool(include_relations),
            "KIND": kind,
        },
    )


def import_ontology_impl(
    server_url: str,
    api_key: str,
    domain_id: str,
    body: dict[str, Any],
    *,
    tenant_id: str | None = None,
) -> Any:
    return _ontology_request(
        server_url,
        api_key,
        "POST",
        f"{_get_ontology_path(tenant_id)}/{_domain_id_value(domain_id)}/batch/import",
        operation="import-ontology",
        json_body=body,
    )


@aidp_ontology_batch_router.post("/domains/{domain_id}/export")
async def export_ontology(
    request: Request,
    domain_id: Annotated[str, _domain_id_path()],
    body: OntologyExportRequest,
) -> JSONResponse:
    user_id, tenant_id = await _auth(request)
    _require_ontology_manager(user_id, tenant_id)
    server_url, api_key = _credentials()
    payload = await run_blocking(
        "aidp-ontology-export",
        export_ontology_impl,
        server_url,
        api_key,
        domain_id,
        include_properties=body.include_properties,
        include_relations=body.include_relations,
        kind=body.kind,
        lane="control-io",
        owner="config",
    )
    # AIDP can return an error envelope with HTTP 200, even with a task id.
    code, reason = _aidp_error_fields(payload)
    if isinstance(payload, dict):
        status = payload.get("error_code", payload.get("code"))
        error_body = payload.get("error")
        if (
            code not in (None, 0, 200)
            or (isinstance(status, str) and status not in ("", "0", "200"))
            or payload.get("success") is False
            or (isinstance(error_body, str) and error_body.strip())
            or (isinstance(error_body, dict) and ("code" in error_body or "message" in error_body))
            or (status is None and (payload.get("error_msg") or payload.get("error_message")))
        ):
            raise AppException(
                ErrorCode.AIDP_RESPONSE_ERROR,
                reason or "AIDP rejected the ontology export",
                details={"operation": "export-ontology", "upstream_code": code, "upstream_reason": reason},
            )
    try:
        normalized = normalize_export_result(payload)
    except ValueError as error:
        raise AppException(
            ErrorCode.AIDP_RESPONSE_ERROR,
            reason or "AIDP export response is missing ontology data",
            details={"operation": "export-ontology"},
        ) from error
    if normalized.get("accepted"):
        return JSONResponse(status_code=HTTPStatus.OK, content=normalized)
    try:
        domain = await run_blocking(
            "aidp-ontology-export-domain",
            get_ontology_domain_impl,
            server_url,
            api_key,
            domain_id,
            lane="control-io",
            owner="config",
        )
    except AppException as error:
        logger.warning(
            "AIDP export filename lookup failed for domain %s: %s", domain_id, error
        )
        domain = {}
    domain_name = domain.get("name") or domain.get("display_name") or ""
    normalized["filename"] = sanitize_export_filename(
        domain_name, fallback=f"ontology-{domain_id}"
    )
    return JSONResponse(status_code=HTTPStatus.OK, content=normalized)


@aidp_ontology_batch_router.post("/domains/{domain_id}/import")
async def import_ontology(
    request: Request,
    domain_id: Annotated[str, _domain_id_path()],
    body: OntologyImportRequest,
) -> JSONResponse:
    user_id, tenant_id = await _auth(request)
    _require_ontology_manager(user_id, tenant_id)
    server_url, api_key = _credentials()
    try:
        domain = await run_blocking(
            "aidp-ontology-import-domain",
            get_ontology_domain_impl,
            server_url,
            api_key,
            domain_id,
            lane="control-io",
            owner="config",
        )
    except AppException as error:
        logger.warning("AIDP import domain lookup failed for %s: %s", domain_id, error)
        domain = {}
    domain_name = (
        domain.get("name") or domain.get("display_name") or domain.get("od_name")
    )
    if not isinstance(domain_name, str) or not domain_name.strip():
        raise _bad_request("cannot read the target ontology name; import cancelled")
    try:
        import_body, counts = build_import_request(body.document, domain_name.strip())
    except OntologyImportValidationError as error:
        logger.info(
            "Ontology import file %s rejected before submit with %d validation errors",
            body.file_name,
            len(error.errors),
        )
        raise _bad_request("import file validation failed", error.errors) from error

    payload = await run_blocking(
        "aidp-ontology-import",
        import_ontology_impl,
        server_url,
        api_key,
        domain_id,
        import_body,
        lane="control-io",
        owner="config",
    )
    if is_async_task_payload(payload):
        result = async_task_summary(payload)
        result["counts"] = counts
        return JSONResponse(status_code=HTTPStatus.OK, content=result)
    result = normalize_import_result(payload)
    result["counts"] = counts
    result["errors"] = normalize_import_errors(payload)
    return JSONResponse(status_code=HTTPStatus.OK, content=result)
