# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Apply automation run state transitions under shared task and run locks."""

import json
from datetime import datetime, timezone
from hashlib import sha256

from contracts.automation import AutomationRunStatus
from contracts.errors.exceptions import AutomationNotFoundError
from infrastructure.agent_output.prepared_projection import ProjectedRun
from infrastructure.automation_schedule import advance_scheduled_task
from infrastructure.rdb import automation_execution as execution_store

ACTIVE_RUN_STATUSES = ["QUEUED", "RUNNING"]
CANCEL_MESSAGE = "Automation run was canceled by user."


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _parse_dt(value) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _owns_occurrence(session, task, scheduled, owner, *, require_active=True) -> bool:
    return bool(
        task and (not require_active or task.get("status") == "ACTIVE")
        and task.get("next_fire_at") is not None
        and _parse_dt(task["next_fire_at"]) == _parse_dt(scheduled)
        and task.get("lock_owner") == owner
        and task.get("lock_until") is not None
        and execution_store.lease_is_unexpired(session, _parse_dt(task["lock_until"]))
    )


def finish_legacy_run(
    run: dict, task: dict, status: str, extra: dict, *,
    user_cancel: bool = False, store=execution_store, clock=_utcnow, occurrence_is_owned=_owns_occurrence,
    advance_schedule=advance_scheduled_task,
) -> tuple[dict, bool]:
    """Return the persisted run and whether this caller won its terminal transition."""
    with store.task_run_transaction(
        task["task_id"], task["tenant_id"], task["user_id"], run["run_id"],
    ) as (session, current_task, current_run):
        if not current_task or not current_run:
            return run, False
        if current_run["status"] not in ACTIVE_RUN_STATUSES:
            return current_run, False
        scheduled = current_run.get("trigger_type") == "SCHEDULED"
        owner = run.get("_lease_owner")
        if scheduled and owner and not user_cancel and not occurrence_is_owned(
            session, current_task, current_run["scheduled_fire_at"], owner, require_active=False,
        ):
            return current_run, False
        now = clock()
        started_at = _parse_dt(current_run["started_at"]) if current_run.get("started_at") else now
        updated = store.update_run(run["run_id"], {
            **extra, "status": status, "finished_at": now,
            "duration_ms": max(0, int((now - started_at).total_seconds() * 1000)),
        }, task["user_id"], expected_statuses=ACTIVE_RUN_STATUSES, db_session=session)
        if not updated:
            return current_run, False
        values = {"last_fire_at": now, "last_run_status": status,
                  "last_error": extra.get("error_message")}
        # An edited/reclaimed schedule must not be advanced by an old run.
        same_occurrence = (
            scheduled and current_task.get("next_fire_at") is not None
            and _parse_dt(current_task["next_fire_at"]) == _parse_dt(current_run["scheduled_fire_at"])
        )
        if same_occurrence:
            count, next_fire, task_status = advance_schedule(current_task, now)
            failures = int(current_task.get("consecutive_failures") or 0)
            if status == "SUCCEEDED":
                failures = 0
            elif status in {"FAILED", "TIMEOUT"}:
                failures += 1
                if failures >= 5 and next_fire is not None:
                    task_status = "PAUSED_BY_SYSTEM"
            if current_task.get("status") in {"PAUSED", "PAUSED_BY_SYSTEM"}:
                task_status = current_task["status"]
            values.update(status=task_status, fire_count=count, next_fire_at=next_fire,
                          consecutive_failures=failures, lock_owner=None, lock_until=None)
        store.update_task(
            task["task_id"], task["tenant_id"], task["user_id"], values, db_session=session,
        )
        return updated, True


def _cancel_legacy_run(run: dict, tenant_id: str, user_id: str) -> tuple[dict, bool]:
    task = execution_store.get_task(run["task_id"], tenant_id, user_id)
    if not task:
        raise AutomationNotFoundError("Automation task not found.")
    return finish_legacy_run(
        run, task, AutomationRunStatus.CANCELED.value,
        {"error_code": "AUTOMATION_RUN_CANCELED", "error_message": CANCEL_MESSAGE}, user_cancel=True,
    )


def prepare_run_cancellation(
    run_id: int, tenant_id: str, user_id: str, *, store=execution_store, cancel_legacy=_cancel_legacy_run,
) -> tuple[dict, dict | None]:
    """Persist a scoped cancellation and return the exact execution that may be stopped."""
    run = store.get_run(run_id, tenant_id, user_id)
    if not run:
        raise AutomationNotFoundError("Automation run not found.")
    if run["status"] not in ACTIVE_RUN_STATUSES:
        return run, None

    if run.get("projection_message_index") is not None:
        canceled = store.cancel_run(run_id, tenant_id, user_id, CANCEL_MESSAGE)
        return (
            canceled or store.get_run(run_id, tenant_id, user_id) or run,
            run if canceled else None,
        )
    canceled, won = cancel_legacy(run, tenant_id, user_id)
    return canceled, run if won else None



def finish_prepared_run_state(
    run: dict, task: dict, status: str, extra: dict, *,
    store=execution_store, clock=_utcnow, advance_schedule=advance_scheduled_task,
) -> dict:
    """Persist a prepared run outcome and update the task in one transaction."""
    now = clock()
    started_at = _parse_dt(run["started_at"]) if run.get("started_at") else now
    duration_ms = int((now - started_at).total_seconds() * 1000)
    run_values = {**extra, "status": status, "finished_at": now, "duration_ms": duration_ms}
    if status == AutomationRunStatus.CANCELED.value:
        finished_at = _parse_dt(run["finished_at"])
        run_values["finished_at"] = finished_at
        run_values["duration_ms"] = int((finished_at - started_at).total_seconds() * 1000)
    fire_count = int(task.get("fire_count") or 0)
    next_fire_at = task.get("next_fire_at")
    task_status = task.get("status", "ACTIVE")
    consecutive_failures = int(task.get("consecutive_failures") or 0)
    is_scheduled_run = run.get("trigger_type") == "SCHEDULED"
    if is_scheduled_run:
        fire_count, next_fire_at, task_status = advance_schedule(task, now)
        if status == AutomationRunStatus.SUCCEEDED.value:
            consecutive_failures = 0
        elif status in {AutomationRunStatus.FAILED.value, AutomationRunStatus.TIMEOUT.value}:
            consecutive_failures += 1
            if consecutive_failures >= 5 and next_fire_at is not None:
                task_status = "PAUSED_BY_SYSTEM"

    current_task = store.get_task(
        task["task_id"],
        task["tenant_id"],
        task["user_id"],
    )
    if current_task and current_task.get("status") in {
        "PAUSED",
        "PAUSED_BY_SYSTEM",
    }:
        task_status = current_task["status"]

    task_values = {
        "status": task_status,
        "last_fire_at": now,
        "last_run_status": status,
        "last_error": extra.get("error_message"),
        "consecutive_failures": consecutive_failures,
        "fire_count": fire_count,
        "next_fire_at": next_fire_at,
        "lock_owner": None,
        "lock_until": None,
    }
    return (store.finish_prepared_run(run, run_values, task_values)
            or store.get_run(run["run_id"], task["tenant_id"], task["user_id"])
            or run)


def finish_prepared_projection(
    run: dict, task: dict, projected: ProjectedRun | None, *,
    finish_run=finish_prepared_run_state, store=execution_store,
) -> dict:
    extra = {"projection_message_index": None, "projection_memory_agent_id": None}
    if projected is not None:
        extra["assistant_message_id"] = projected.assistant_message_id
    if run["status"] == AutomationRunStatus.CANCELED.value:
        return finish_run(run, task, AutomationRunStatus.CANCELED.value, {
            **extra, "error_message": run.get("error_message"),
        })
    if run["status"] == AutomationRunStatus.TIMEOUT.value:
        updated = run
    elif projected is not None and projected.status == "completed":
        updated = finish_run(run, task, AutomationRunStatus.SUCCEEDED.value, extra)
    else:
        updated = finish_run(run, task, AutomationRunStatus.FAILED.value, {
            **extra, "error_code": "AUTOMATION_RUN_FAILED",
            "error_message": "AgentOS did not complete the automation run with a recoverable output.",
        })
    if updated["status"] == AutomationRunStatus.TIMEOUT.value:
        updated = store.update_run(
            run["run_id"], extra, run["user_id"], expected_statuses=[updated["status"]],
        ) or updated
    return updated



def automation_task_revision(task: dict) -> str:
    """Pin the execution settings read before capability validation."""
    keys = (
        "task_id", "tenant_id", "user_id", "conversation_id", "agent_id", "agent_version_no",
        "instruction", "capability_bindings", "runtime_snapshot", "timeout_seconds",
    )
    payload = {key: task.get(key) for key in keys}
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    return sha256(encoded).hexdigest()
