# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Transactions for automation execution shared by Runtime and Management."""

from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from uuid import uuid4

from sqlalchemy import func, insert, select, update

from contracts.errors.exceptions import AutomationNotFoundError

from infrastructure.rdb.audit_fields import add_creation_tracking, add_update_tracking
from infrastructure.rdb.automation_ownership import AgentAutomationRun, AgentAutomationTask
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.orm import as_dict


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _owned_tasks(tenant_id: str, user_id: str):
    return select(AgentAutomationTask).where(
        AgentAutomationTask.tenant_id == tenant_id,
        AgentAutomationTask.user_id == user_id,
        AgentAutomationTask.delete_flag == "N",
    )


def get_task(task_id: int, tenant_id: str, user_id: str, db_session=None) -> Optional[Dict[str, Any]]:
    with get_db_session(db_session) as session:
        task = session.execute(
            _owned_tasks(tenant_id, user_id).where(AgentAutomationTask.task_id == task_id)
        ).scalar_one_or_none()
        return as_dict(task) if task else None


def get_task_by_conversation(
    conversation_id: int,
    user_id: str,
    include_deleted: bool = False,
) -> Optional[Dict[str, Any]]:
    with get_db_session() as session:
        conditions = [
            AgentAutomationTask.conversation_id == conversation_id,
            AgentAutomationTask.user_id == user_id,
        ]
        if not include_deleted:
            conditions.extend(
                [
                    AgentAutomationTask.delete_flag == "N",
                    AgentAutomationTask.status != "DELETED",
                ]
            )
        task = session.execute(select(AgentAutomationTask).where(*conditions)).scalar_one_or_none()
        return as_dict(task) if task else None


def update_task(task_id: int, tenant_id: str, user_id: str, values: Dict[str, Any], db_session=None) -> Optional[Dict[str, Any]]:
    data = add_update_tracking(
        {
            **values,
            "update_time": _utcnow(),
        },
        user_id,
    )
    with get_db_session(db_session) as session:
        task = session.execute(
            update(AgentAutomationTask)
            .where(
                AgentAutomationTask.task_id == task_id,
                AgentAutomationTask.tenant_id == tenant_id,
                AgentAutomationTask.user_id == user_id,
                AgentAutomationTask.delete_flag == "N",
            )
            .values(**data)
            .returning(AgentAutomationTask)
        ).scalar_one_or_none()
        return as_dict(task) if task else None


def update_run(
    run_id: int,
    values: Dict[str, Any],
    user_id: Optional[str] = None,
    expected_statuses: Optional[List[str]] = None,
    *,
    tenant_id: str | None = None,
    expected_source: dict[str, Any] | None = None,
    db_session=None,
) -> Optional[Dict[str, Any]]:
    data = {
        **values,
        "update_time": _utcnow(),
    }
    if user_id:
        data = add_update_tracking(data, user_id)
    with get_db_session(db_session) as session:
        conditions = [
            AgentAutomationRun.run_id == run_id,
            AgentAutomationRun.delete_flag == "N",
        ]
        if expected_statuses:
            conditions.append(AgentAutomationRun.status.in_(expected_statuses))
        if tenant_id is not None:
            conditions.extend((AgentAutomationRun.tenant_id == tenant_id, AgentAutomationRun.user_id == user_id))
        if expected_source is not None:
            conditions.extend((
                AgentAutomationRun.generated_prompt == expected_source["generated_prompt"],
                AgentAutomationRun.user_message_id == expected_source["user_message_id"],
            ))
        run = session.execute(
            update(AgentAutomationRun).where(*conditions).values(**data).returning(AgentAutomationRun)
        ).scalar_one_or_none()
        return as_dict(run) if run else None


def get_run(run_id: int, tenant_id: str, user_id: str) -> Optional[Dict[str, Any]]:
    with get_db_session() as session:
        run = session.execute(
            select(AgentAutomationRun).where(
                AgentAutomationRun.run_id == run_id,
                AgentAutomationRun.tenant_id == tenant_id,
                AgentAutomationRun.user_id == user_id,
                AgentAutomationRun.delete_flag == "N",
            )
        ).scalar_one_or_none()
        return as_dict(run) if run else None


def list_pending_manual_projections(after_run_id: int, limit: int) -> list[dict]:
    run, task = AgentAutomationRun, AgentAutomationTask
    with get_db_session() as session:
        rows = session.scalars(select(run).join(task, task.task_id == run.task_id).where(
            run.run_id > after_run_id, run.trigger_type == "MANUAL",
            run.runtime_run_id.is_not(None), run.projection_message_index.is_not(None),
            run.delete_flag == "N", task.delete_flag == "N",
            task.tenant_id == run.tenant_id, task.user_id == run.user_id,
            task.conversation_id == run.conversation_id,
        ).order_by(run.run_id).limit(limit))
        return [as_dict(row) for row in rows]


def cancel_run(run_id: int, tenant_id: str, user_id: str, reason: str) -> Optional[Dict[str, Any]]:
    with get_db_session() as session:
        run = session.execute(
            update(AgentAutomationRun)
            .where(
                AgentAutomationRun.run_id == run_id,
                AgentAutomationRun.tenant_id == tenant_id,
                AgentAutomationRun.user_id == user_id,
                AgentAutomationRun.status.in_(["QUEUED", "RUNNING"]),
                AgentAutomationRun.delete_flag == "N",
            )
            .values(
                status="CANCELED",
                error_code="AUTOMATION_RUN_CANCELED",
                error_message=reason,
                finished_at=_utcnow(),
                update_time=_utcnow(),
                updated_by=user_id,
            )
            .returning(AgentAutomationRun)
        ).scalar_one_or_none()
        return as_dict(run) if run else None


@contextmanager
def task_run_transaction(task_id: int, tenant_id: str, user_id: str, run_id=None):
    """Serialize admission/finalization with task-before-run row locks."""
    with get_db_session() as session:
        task = session.execute(select(AgentAutomationTask).where(
            AgentAutomationTask.task_id == task_id,
            AgentAutomationTask.tenant_id == tenant_id,
            AgentAutomationTask.user_id == user_id,
            AgentAutomationTask.delete_flag == "N",
        ).with_for_update()).scalar_one_or_none()
        run = None
        if task is not None and run_id is not None:
            run = session.execute(select(AgentAutomationRun).where(
                AgentAutomationRun.run_id == run_id,
                AgentAutomationRun.task_id == task_id,
                AgentAutomationRun.tenant_id == tenant_id,
                AgentAutomationRun.user_id == user_id,
                AgentAutomationRun.delete_flag == "N",
            ).with_for_update()).scalar_one_or_none()
        yield session, as_dict(task) if task else None, as_dict(run) if run else None


def lease_is_unexpired(session, lock_until: datetime) -> bool:
    """Check the database clock after the caller has acquired the task locks."""
    return session.scalar(select(func.clock_timestamp() < lock_until)) is True


def finish_prepared_run(run: dict, run_values: dict, task_values: dict) -> dict | None:
    """Advance the task and finish its projected run atomically."""
    task_model, run_model = AgentAutomationTask, AgentAutomationRun
    user_id, tenant_id = run["user_id"], run["tenant_id"]
    scheduled = run["trigger_type"] == "SCHEDULED"
    with get_db_session() as session:
        task = session.scalar(select(task_model).where(
            task_model.task_id == run["task_id"], task_model.delete_flag == "N",
            task_model.user_id == user_id, task_model.tenant_id == tenant_id,
            task_model.conversation_id == run["conversation_id"],
        ).with_for_update())
        if task is None:
            return None
        if scheduled and task.lock_until and task.lock_until > _utcnow():
            if task.lock_owner != run.get("_lease_owner"):
                return None
        now = _utcnow()
        updated = session.scalar(update(run_model).where(
            run_model.run_id == run["run_id"], run_model.task_id == task.task_id,
            run_model.user_id == user_id, run_model.tenant_id == tenant_id,
            run_model.conversation_id == run["conversation_id"],
            run_model.delete_flag == "N", run_model.status == run["status"],
            run_model.projection_message_index.is_not(None),
        ).values(**run_values, update_time=now, updated_by=user_id).returning(run_model))
        if updated is None:
            return None
        task_values = task_values.copy()
        if task.status in ("PAUSED", "PAUSED_BY_SYSTEM"):
            task_values["status"] = task.status
        if not scheduled:
            task_values = {key: task_values[key] for key in ("last_fire_at", "last_run_status", "last_error")}
        for key, value in task_values.items():
            setattr(task, key, value)
        task.update_time = now
        task.updated_by = user_id
        return as_dict(updated)


def create_task(task_data: Dict[str, Any], user_id: str, db_session=None) -> Dict[str, Any]:
    data = {
        **task_data,
        "delete_flag": "N",
    }
    data = add_creation_tracking(data, user_id)
    with get_db_session(db_session) as session:
        stmt = insert(AgentAutomationTask).values(**data).returning(AgentAutomationTask)
        task = session.execute(stmt).scalar_one()
        return as_dict(task)



def has_active_run_for_conversation(conversation_id: int, user_id: str, tenant_id: str, *, db_session=None) -> bool:
    run = AgentAutomationRun
    statement = select(run.run_id).where(
        run.conversation_id == conversation_id, run.user_id == user_id, run.tenant_id == tenant_id,
        run.status.in_(["QUEUED", "RUNNING"]), run.delete_flag == "N",
    ).limit(1)
    with get_db_session(db_session) as session:
        return session.scalar(statement) is not None


def create_manual_run(
    task: dict, *, conversation_busy: bool, inspection_failed: bool,
) -> tuple[dict, dict]:
    """Reserve a manual run under the same task lock used by the scheduler."""
    user_id, tenant_id = task["user_id"], task["tenant_id"]
    with task_run_transaction(task["task_id"], tenant_id, user_id) as (session, current, _):
        if current is None or current["conversation_id"] != task["conversation_id"]:
            raise AutomationNotFoundError("Automation task not found.")
        busy = conversation_busy or has_active_run_for_conversation(
            current["conversation_id"], user_id, tenant_id, db_session=session,
        )
        now = _utcnow()
        next_fire = current.get("next_fire_at")
        if isinstance(next_fire, str):
            next_fire = datetime.fromisoformat(next_fire)
        values = {
            "task_id": current["task_id"], "tenant_id": tenant_id, "user_id": user_id,
            "conversation_id": current["conversation_id"], "scheduled_fire_at": next_fire or now,
            "actual_fire_at": now, "started_at": now, "trigger_type": "MANUAL",
            "status": "RUNNING", "runtime_run_id": uuid4().hex, "delete_flag": "N",
        }
        if busy:
            values.update(
                status="SKIPPED", error_code="AUTOMATION_RUN_ALREADY_ACTIVE",
                error_message="Conversation already has an active automation run.",
            )
        elif inspection_failed:
            values.update(
                status="FAILED", error_code="AUTOMATION_RUN_FAILED",
                error_message="The conversation execution state is unavailable.",
            )
        if values["status"] != "RUNNING":
            values.update(finished_at=now, duration_ms=0)
            update_task(current["task_id"], tenant_id, user_id, {
                "last_fire_at": now, "last_run_status": values["status"], "last_error": values["error_message"],
            }, db_session=session)
        run = session.scalar(insert(AgentAutomationRun).values(
            **add_creation_tracking(values, user_id),
        ).returning(AgentAutomationRun))
        return current, as_dict(run)
