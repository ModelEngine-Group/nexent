# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Tenant-scoped Dreaming preferences, scheduling and manual runs."""
from datetime import datetime, timezone
from typing import Optional
from zoneinfo import ZoneInfo

from contracts.agent.automation import ScheduleTrigger
from contracts.constants.constants import USER_DREAMING_SCOPE
from contracts.constants.environment import (
    DREAMING_LONG_TERM_LENGTH_TOLERANCE_PERCENT,
    DREAMING_LONG_TERM_MAX_CHARS,
    DREAMING_SOURCE_LIMIT,
    DREAMING_SUMMARIZATION_MAX_ATTEMPTS,
)
from contracts.conversation.memory import DreamingScheduleRequest
from contracts.access.roles import roles_from_record
from infrastructure.rdb.role_permissions import check_role_permission
from infrastructure.rdb.membership import get_user_tenant_by_user_id
from management.services.configuration.user.memory import set_dreaming_switch
from management.db.memory import dreaming as memory_dreaming_db
from infrastructure.automation_schedule import compute_next_fire_at
from management.services.memory.access import dreaming_allowed
from nexent.scheduler import ScheduleMode, ScheduleRuleType


def resolve_target_user(caller_user_id: str, tenant_id: str, target_user_id: Optional[str], *,
                        tenant_capability: str) -> tuple[str, str] | None:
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
        return None
    target = get_user_tenant_by_user_id(target_user_id) or {}
    if target.get("tenant_id") != tenant_id:
        return None
    return target_user_id, tenant_id


def effective_parameters(tenant_id: str, user_id: str):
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


def read_schedule(tenant_id: str, user_id: str):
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


def save_schedule(tenant_id: str, user_id: str, actor_user_id: str, payload: DreamingScheduleRequest):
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


def queue_manual_run(tenant_id: str, user_id: str):
    if not dreaming_allowed(tenant_id, user_id):
        return None
    run_id = memory_dreaming_db.create_audit(
        tenant_id,
        user_id,
        USER_DREAMING_SCOPE,
        trigger_source="manual",
        status="queued",
    )
    return {"run_id": run_id, "status": "queued"}


def configure_dreaming(tenant_id: str, user_id: str, enabled: bool, delete_history: bool) -> bool:
    if not set_dreaming_switch(user_id, enabled):
        return False
    if not enabled:
        schedule = memory_dreaming_db.get_schedule(tenant_id, user_id, USER_DREAMING_SCOPE)
        if schedule:
            memory_dreaming_db.upsert_schedule(
                tenant_id,
                user_id,
                USER_DREAMING_SCOPE,
                enabled=False,
                rule_type=schedule["rule_type"],
                timezone_name=schedule["timezone"],
                start_at=datetime.fromisoformat(schedule["start_at"]),
                cron_expr=schedule["cron_expr"],
                interval_seconds=schedule["interval_seconds"],
                next_fire_at=None,
                actor_user_id=user_id,
            )
        if delete_history:
            memory_dreaming_db.delete_user_dreaming_history(tenant_id, user_id)
    return True
