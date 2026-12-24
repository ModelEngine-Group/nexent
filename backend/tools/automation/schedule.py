# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Calculate automation fire times without constructing the scheduler."""

from datetime import datetime, timezone

from contracts.agent.automation import ScheduleTrigger
from contracts.errors.exceptions import AutomationScheduleInvalidError
from infrastructure.system_configuration.runtime import get_config_snapshot
from nexent.scheduler import ScheduleSpec, compute_next_fire_at as compute_sdk_next_fire_at, is_valid_cron_expression


def compute_next_fire_at(
    trigger: ScheduleTrigger,
    after: datetime,
    fire_count: int,
) -> datetime | None:
    spec = ScheduleSpec(
        mode=trigger.mode,
        rule_type=trigger.rule_type,
        timezone=trigger.timezone,
        start_at=trigger.start_at,
        end_at=trigger.end_at,
        cron_expr=trigger.cron_expr,
        interval_seconds=trigger.interval_seconds,
        max_fire_count=trigger.max_fire_count,
    )
    return compute_sdk_next_fire_at(spec, after, fire_count)


def advance_scheduled_task(task: dict, after: datetime, *, compute_next=compute_next_fire_at):
    """Advance one scheduled occurrence without consuming a manual run."""
    fire_count = int(task.get("fire_count") or 0) + 1
    trigger = ScheduleTrigger.model_validate(task["schedule_config"])
    next_fire_at = compute_next(trigger, after, fire_count)
    status = task.get("status", "ACTIVE") if next_fire_at is not None else "COMPLETED"
    return fire_count, next_fire_at, status


def _as_utc(value: datetime) -> datetime:
    return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)


def validate_schedule_policy(trigger: ScheduleTrigger, now: datetime) -> None:
    if trigger.mode.value == "ONCE" and _as_utc(trigger.start_at) <= _as_utc(now):
        raise AutomationScheduleInvalidError(
            "Automation execution time must be in the future.",
            details={"start_at": trigger.start_at.isoformat()},
        )
    if trigger.rule_type.value == "CRON" and not is_valid_cron_expression(trigger.cron_expr or ""):
        raise AutomationScheduleInvalidError(
            "Automation cron expression is invalid.",
            details={"cron_expr": trigger.cron_expr},
        )
    if trigger.rule_type.value == "INTERVAL" and trigger.interval_seconds is not None:
        minimum = int(
            get_config_snapshot().get("AGENT_AUTOMATION_MIN_INTERVAL_SECONDS")
        )
        if trigger.interval_seconds < minimum:
            raise AutomationScheduleInvalidError(
                f"Automation interval must be at least {minimum} seconds.",
                details={
                    "min_interval_seconds": minimum,
                    "interval_seconds": trigger.interval_seconds,
                },
            )
