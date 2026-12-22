# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Manual Dreaming run and audit endpoints."""

from http import HTTPStatus
from typing import Annotated, Optional

from fastapi import APIRouter, Header, HTTPException, Query

from contracts.constants.constants import USER_DREAMING_SCOPE
from contracts.conversation.memory import DreamingRunRequest, DreamingScheduleRequest
from management.services.memory.dreaming import preferences
from management.services.memory.dreaming.service import DreamingRunError, get_memory_dreaming_service
from permission.authentication.session import get_current_user_id

router = APIRouter(prefix="/memory/dreaming", tags=["memory-dreaming"])


def _resolve_target_user(
    authorization: Optional[str],
    target_user_id: Optional[str],
    *,
    tenant_capability: str,
) -> tuple[str, str]:
    caller_user_id, tenant_id = get_current_user_id(authorization)
    target = preferences.resolve_target_user(
        caller_user_id, tenant_id, target_user_id, tenant_capability=tenant_capability,
    )
    if target is None:
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail="Resource not found")
    return target


@router.get("/parameters")
def get_dreaming_parameters(
    authorization: Annotated[Optional[str], Header()] = None,
):
    """Expose effective read-only build parameters for an authenticated user."""
    user_id, tenant_id = get_current_user_id(authorization)
    return preferences.effective_parameters(tenant_id, user_id)


@router.get("/schedule")
def get_dreaming_schedule(
    agent_id: Annotated[Optional[str], Query()] = None,
    authorization: Annotated[Optional[str], Header()] = None,
    target_user_id: Annotated[Optional[str], Query()] = None,
):
    user_id, tenant_id = _resolve_target_user(authorization, target_user_id, tenant_capability="VIEW_TENANT")
    return preferences.read_schedule(tenant_id, user_id)


@router.put("/schedule")
def put_dreaming_schedule(
    payload: DreamingScheduleRequest,
    authorization: Annotated[Optional[str], Header()] = None,
):
    user_id, tenant_id = _resolve_target_user(authorization, payload.target_user_id, tenant_capability="EDIT_TENANT")
    actor_user_id, _ = get_current_user_id(authorization)
    return preferences.save_schedule(tenant_id, user_id, actor_user_id, payload)


@router.post("/run", status_code=HTTPStatus.ACCEPTED)
def run_dreaming(
    payload: DreamingRunRequest,
    authorization: Annotated[Optional[str], Header()] = None,
):
    user_id, tenant_id = _resolve_target_user(
        authorization,
        payload.target_user_id,
        tenant_capability="EDIT_TENANT",
    )
    try:
        queued = preferences.queue_manual_run(tenant_id, user_id)
        if queued is None:
            raise HTTPException(status_code=HTTPStatus.CONFLICT, detail="Automatic memory or Dreaming is disabled")
        return queued
    except DreamingRunError as exc:
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=str(exc)) from exc


@router.get("/audit")
def list_dreaming_audits(
    authorization: Annotated[Optional[str], Header()] = None,
    agent_id: Annotated[Optional[str], Query()] = None,
    run_id: Annotated[Optional[int], Query(ge=1)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    target_user_id: Annotated[Optional[str], Query()] = None,
):
    user_id, tenant_id = _resolve_target_user(
        authorization,
        target_user_id,
        tenant_capability="VIEW_TENANT",
    )
    return get_memory_dreaming_service().list_audits(
        tenant_id,
        user_id,
        agent_id=USER_DREAMING_SCOPE,
        run_id=run_id,
        limit=limit,
    )
