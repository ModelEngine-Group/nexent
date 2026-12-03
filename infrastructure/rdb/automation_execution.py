# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Transactions for automation execution shared by Runtime and Management."""

from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import func, select, update

from infrastructure.rdb.audit_fields import add_update_tracking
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
