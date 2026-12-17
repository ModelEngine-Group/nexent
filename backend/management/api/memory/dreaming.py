# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Manual Dreaming run and audit endpoints."""

from datetime import datetime, timezone
from http import HTTPStatus
from typing import Annotated, Literal, Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Header, HTTPException, Query
from pydantic import BaseModel, Field, model_validator

from contracts.automation import ScheduleTrigger
from contracts.constants.constants import USER_DREAMING_SCOPE
from contracts.constants.environment import (
    DREAMING_LONG_TERM_LENGTH_TOLERANCE_PERCENT,
    DREAMING_LONG_TERM_MAX_CHARS,
    DREAMING_SOURCE_LIMIT,
    DREAMING_SUMMARIZATION_MAX_ATTEMPTS,
)
from contracts.memory import DreamingRunRequest, DreamingScheduleRequest
from contracts.roles import roles_from_record
from management.services.identity.session import get_current_user_id
from management.db.permission.roles import check_role_permission
from management.db.identity.membership import get_user_tenant_by_user_id
from management.db.memory import dreaming as memory_dreaming_db
from infrastructure.automation_schedule import compute_next_fire_at
from management.services.automation.scheduler import is_valid_cron_expression
from management.services.memory.access import dreaming_allowed
from management.services.memory.dreaming.service import (
    DreamingConflictError,
    DreamingRunError,
    get_memory_dreaming_service,
)
from nexent.scheduler import ScheduleMode, ScheduleRuleType

router = APIRouter(prefix="/memory/dreaming", tags=["memory-dreaming"])


def _resolve_target_user(
    authorization: Optional[str],
    target_user_id: Optional[str],
    *,
    tenant_capability: str,
) -> tuple[str, str]:
    caller_user_id, tenant_id = get_current_user_id(authorization)
    if not target_user_id or target_user_id == caller_user_id:
        return caller_user_id, tenant_id
    caller = get_user_tenant_by_user_id(caller_user_id) or {}
    caller_role = roles_from_record(caller)
    if not check_role_permission(
        caller_role,
        permission_category="RESOURCE",
        permission_type="DREAMING",
        permission_subtype=tenant_capability,
    ):
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail="Resource not found")
    target = get_user_tenant_by_user_id(target_user_id) or {}
    if target.get("tenant_id") != tenant_id:
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail="Resource not found")
    return target_user_id, tenant_id


@router.get("/parameters")
def get_dreaming_parameters(
    authorization: Annotated[Optional[str], Header()] = None,
):
    """Expose effective read-only build parameters for an authenticated user."""
    user_id, tenant_id = get_current_user_id(authorization)
    thresholds = memory_dreaming_db.get_thresholds(tenant_id, user_id, USER_DREAMING_SCOPE)
    source_limit = DREAMING_SOURCE_LIMIT
    long_term_max_chars = DREAMING_LONG_TERM_MAX_CHARS
    long_term_length_tolerance_percent = DREAMING_LONG_TERM_LENGTH_TOLERANCE_PERCENT
    summarization_max_attempts = DREAMING_SUMMARIZATION_MAX_ATTEMPTS
    if thresholds:
        if thresholds.get("source_limit") is not None:
            source_limit = thresholds["source_limit"]
        if thresholds.get("long_term_max_chars") is not None:
            long_term_max_chars = thresholds["long_term_max_chars"]
        if thresholds.get("long_term_length_tolerance_percent") is not None:
            long_term_length_tolerance_percent = thresholds["long_term_length_tolerance_percent"]
        if thresholds.get("summarization_max_attempts") is not None:
            summarization_max_attempts = thresholds["summarization_max_attempts"]
    return {
        "source_limit": source_limit,
        "long_term_max_chars": long_term_max_chars,
        "long_term_length_tolerance_percent": long_term_length_tolerance_percent,
        "summarization_max_attempts": summarization_max_attempts,
    }


@router.get("/schedule")
def get_dreaming_schedule(
    agent_id: Annotated[Optional[str], Query()] = None,
    authorization: Annotated[Optional[str], Header()] = None,
    target_user_id: Annotated[Optional[str], Query()] = None,
):
    user_id, tenant_id = _resolve_target_user(authorization, target_user_id, tenant_capability="VIEW_TENANT")
    schedule = memory_dreaming_db.get_schedule(tenant_id, user_id, USER_DREAMING_SCOPE)
    return schedule or {
        "agent_id": USER_DREAMING_SCOPE,
        "enabled": False,
        "rule_type": "CRON",
        "timezone": "Asia/Shanghai",
        "start_at": None,
        "cron_expr": "0 3 * * *",
        "interval_seconds": None,
        "next_fire_at": None,
        "last_fire_at": None,
        "fire_count": 0,
        "min_score": None,
        "min_recall_count": None,
        "min_unique_queries": None,
        "source_limit": None,
        "long_term_max_chars": None,
        "long_term_length_tolerance_percent": None,
        "summarization_max_attempts": None,
        **(memory_dreaming_db.get_thresholds(tenant_id, user_id, USER_DREAMING_SCOPE) or {}),
    }


@router.put("/schedule")
def put_dreaming_schedule(
    payload: DreamingScheduleRequest,
    authorization: Annotated[Optional[str], Header()] = None,
):
    user_id, tenant_id = _resolve_target_user(authorization, payload.target_user_id, tenant_capability="EDIT_TENANT")
    actor_user_id, _ = get_current_user_id(authorization)
    now = datetime.now(timezone.utc)
    start_at = payload.start_at or now
    spec = ScheduleTrigger(
        mode=ScheduleMode.RECURRING,
        rule_type=ScheduleRuleType(payload.rule_type),
        timezone=payload.timezone,
        start_at=start_at,
        cron_expr=payload.cron_expr,
        interval_seconds=payload.interval_seconds,
    )
    next_fire_at = compute_next_fire_at(spec, now, 0) if payload.enabled else None
    return memory_dreaming_db.upsert_schedule(
        tenant_id,
        user_id,
        USER_DREAMING_SCOPE,
        enabled=payload.enabled,
        rule_type=payload.rule_type,
        timezone_name=payload.timezone,
        start_at=(
            start_at.replace(tzinfo=ZoneInfo(payload.timezone))
            if start_at.tzinfo is None
            else start_at.astimezone(ZoneInfo(payload.timezone))
        ).replace(tzinfo=None),
        cron_expr=payload.cron_expr,
        interval_seconds=payload.interval_seconds,
        next_fire_at=(next_fire_at.astimezone(timezone.utc).replace(tzinfo=None) if next_fire_at else None),
        actor_user_id=actor_user_id,
        min_score=payload.min_score,
        min_recall_count=payload.min_recall_count,
        min_unique_queries=payload.min_unique_queries,
        source_limit=payload.source_limit,
        long_term_max_chars=payload.long_term_max_chars,
        summarization_max_attempts=payload.summarization_max_attempts,
        **payload.model_dump(include={"long_term_length_tolerance_percent"}, exclude_unset=True),
    )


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
    if not dreaming_allowed(tenant_id, user_id):
        raise HTTPException(status_code=HTTPStatus.CONFLICT, detail="Automatic memory or Dreaming is disabled")
    try:
        run_id = memory_dreaming_db.create_audit(
            tenant_id,
            user_id,
            USER_DREAMING_SCOPE,
            trigger_source="manual",
            status="queued",
        )
        return {"run_id": run_id, "status": "queued"}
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
