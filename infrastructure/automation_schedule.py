# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Calculate automation fire times without constructing the scheduler."""

from datetime import datetime

from contracts.automation import ScheduleTrigger
from nexent.scheduler import ScheduleSpec, compute_next_fire_at as compute_sdk_next_fire_at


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
