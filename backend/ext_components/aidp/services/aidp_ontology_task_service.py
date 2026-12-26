# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""AIDP background task query operations."""

from __future__ import annotations

from typing import Any

from ext_components.aidp.services.aidp_ontology_common import (
    _list_envelope,
    _log_business_failure,
    _ontology_request,
    _resolve_tenant_id,
)


def _get_tasks_path(tenant_id: str | None = None) -> str:
    return f"/KnowledgeBase/Tenants/{_resolve_tenant_id(tenant_id)}/Tasks"


def _normalize_task(item: dict[str, Any]) -> dict[str, Any]:
    task_id = item.get("id") or item.get("task_id")
    progress = item.get("progress")
    return {
        "task_id": str(task_id) if task_id is not None else None,
        "task_type": item.get("task_type") or item.get("type"),
        "status": item.get("status"),
        "progress": progress
        if isinstance(progress, int) and not isinstance(progress, bool)
        else None,
        "description": item.get("description") or "",
        "error_message": item.get("error_message") or "",
        "start_time": item.get("start_time"),
        "end_time": item.get("end_time"),
    }


def list_tasks_impl(
    server_url: str,
    api_key: str,
    *,
    page: int = 1,
    page_size: int = 20,
    task_type: list[str] | None = None,
    tenant_id: str | None = None,
) -> dict[str, Any]:
    """Return one page of tasks.

    AIDP accepts repeated ``task_type`` query parameters, so callers pass the
    full list of ontology task types in one request instead of filtering
    client-side. AIDP has no sort parameter, so the page order is forwarded
    as-is. Sorting newest-first is an upstream contract gap; the proxy must not
    fetch every page to emulate it.
    """
    params: dict[str, Any] = {"page": page, "page_size": page_size}
    task_types = [value for value in (task_type or []) if value]
    if task_types:
        params["task_type"] = task_types
    payload = _ontology_request(
        server_url,
        api_key,
        "GET",
        _get_tasks_path(tenant_id),
        operation="list-tasks",
        params=params,
    )
    _log_business_failure(payload, "list-tasks")
    result = _list_envelope(payload, page=page, page_size=page_size)
    result["value"] = [_normalize_task(item) for item in result["value"]]
    return result


def get_task_impl(
    server_url: str,
    api_key: str,
    task_id: str,
    *,
    tenant_id: str | None = None,
) -> dict[str, Any]:
    payload = _ontology_request(
        server_url,
        api_key,
        "GET",
        f"{_get_tasks_path(tenant_id)}/{task_id}",
        operation="get-task",
    )
    data = payload.get("data") if isinstance(payload, dict) else None
    source = (
        data
        if isinstance(data, dict)
        else (payload if isinstance(payload, dict) else {})
    )
    task = source.get("task") if isinstance(source, dict) else None
    if isinstance(task, dict):
        source = task
    return _normalize_task(source) if isinstance(source, dict) else {}
