# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Signed Management operations for the Runtime northbound A2A ingress."""

import logging

from fastapi import APIRouter, HTTPException, Request

from contracts.agentos import MAX_REQUEST_BYTES, ManagementOperation
from contracts.northbound_a2a import (
    NorthboundA2APrepare,
    NorthboundA2APrepared,
    NorthboundA2AResult,
    NorthboundA2ATask,
)
from management.api.system.agentos_request import read_agentos_callback
from management.db.a2a import repository
from management.services.a2a.service import (
    AgentNotEnabledError,
    EndpointNotFoundError,
    TaskNotFoundError,
    UnsupportedOperationError,
    a2a_server_service,
)
from management.services.agent.preparation.evaluation_snapshot import prepare_a2a_snapshot

logger = logging.getLogger(__name__)
router = APIRouter()


def _owned_task(endpoint_id, task_id, actor):
    task = repository.get_task(task_id)
    if task is None or (
        task.get("endpoint_id"), task.get("caller_tenant_id"), task.get("caller_user_id")
    ) != (endpoint_id, actor.tenant_id, actor.user_id):
        raise HTTPException(status_code=404, detail={"code": "A2A_TASK_NOT_FOUND"})
    return task


@router.post(ManagementOperation.PREPARE_NORTHBOUND_A2A.value, include_in_schema=False)
async def prepare_message(request: Request) -> NorthboundA2APrepared:
    payload, actor = await read_agentos_callback(
        request, ManagementOperation.PREPARE_NORTHBOUND_A2A, NorthboundA2APrepare, max_bytes=MAX_REQUEST_BYTES,
    )
    parsed = a2a_server_service.adapter.parse_a2a_message(payload.message)
    supplied_task = (parsed.get("message") or {}).get("taskId")
    if supplied_task:
        _owned_task(payload.endpoint_id, supplied_task, actor)
    try:
        prepared = a2a_server_service.prepare_message(
            payload.endpoint_id, payload.message, payload.token_id, actor.user_id, actor.tenant_id,
        )
    except EndpointNotFoundError as exc:
        raise HTTPException(status_code=404, detail={"code": "A2A_ENDPOINT_NOT_FOUND", "message": str(exc)}) from exc
    except AgentNotEnabledError as exc:
        raise HTTPException(status_code=503, detail={"code": "A2A_ENDPOINT_DISABLED", "message": str(exc)}) from exc
    except TaskNotFoundError as exc:
        raise HTTPException(status_code=404, detail={"code": "A2A_TASK_NOT_FOUND"}) from exc
    except UnsupportedOperationError as exc:
        raise HTTPException(status_code=409, detail={"code": "A2A_UNSUPPORTED_OPERATION"}) from exc

    snapshot = None
    error = None
    try:
        internal_request = a2a_server_service.build_run_request(prepared)
        agent_request = a2a_server_service.make_agent_request(prepared, internal_request)
        snapshot = await prepare_a2a_snapshot(agent_request, actor.user_id, actor.tenant_id)
    except Exception:
        logger.exception("Failed to prepare an inbound A2A execution snapshot")
    if snapshot is None:
        error = "Agent resources could not be prepared for AgentOS"
    return NorthboundA2APrepared(
        snapshot=snapshot, error=error, task_id=prepared.task_id,
        context_id=prepared.context_id, is_complex=prepared.is_complex,
    )


@router.post(ManagementOperation.GET_NORTHBOUND_A2A_TASK.value, include_in_schema=False)
async def get_task(request: Request) -> dict:
    payload, actor = await read_agentos_callback(
        request, ManagementOperation.GET_NORTHBOUND_A2A_TASK, NorthboundA2ATask,
    )
    _owned_task(payload.endpoint_id, payload.task_id, actor)
    try:
        return a2a_server_service.get_task(payload.task_id, actor.user_id, actor.tenant_id)
    except TaskNotFoundError as exc:
        raise HTTPException(status_code=404, detail={"code": "A2A_TASK_NOT_FOUND"}) from exc


@router.post(ManagementOperation.PROJECT_NORTHBOUND_A2A.value, include_in_schema=False)
async def project_result(request: Request) -> dict:
    payload, actor = await read_agentos_callback(
        request, ManagementOperation.PROJECT_NORTHBOUND_A2A, NorthboundA2AResult, max_bytes=MAX_REQUEST_BYTES,
    )
    if payload.task_id is not None:
        found = repository.finish_task(
            payload.task_id, payload.endpoint_id, actor.tenant_id, actor.user_id, payload.text, failed=payload.failed,
        )
        if not found:
            raise HTTPException(status_code=404, detail={"code": "A2A_TASK_NOT_FOUND"})
    elif payload.failed:
        a2a_server_service._store_error_response(None, payload.text, payload.endpoint_id)
    else:
        a2a_server_service._store_agent_response(None, payload.text, payload.endpoint_id)
    return {}
