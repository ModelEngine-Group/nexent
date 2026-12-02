# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import desc, func, insert, select, text, update

from contracts.automation import AutomationProposalStatus
from infrastructure.rdb.conversation_record import ConversationRecord
from contracts.errors.exceptions import AutomationNotFoundError
from infrastructure.rdb.orm import as_dict
from infrastructure.rdb.client import get_db_session
from management.db.models import AgentAutomationProposal, AgentAutomationRun, AgentAutomationTask
from management.utils.audit_fields import add_creation_tracking, add_update_tracking


WORKBENCH_EXECUTION_KEY = "_workbench_execution"


def workbench_execution_config(
    runtime_snapshot: dict | None, conversation_config: dict | None, conversation_version: int | None,
) -> dict | None:
    """Prefer the confirmed configuration; older tasks use the owned conversation."""
    saved = (runtime_snapshot or {}).get(WORKBENCH_EXECUTION_KEY)
    if saved is not None:
        return saved
    if conversation_config is None:
        return None
    return {"config": conversation_config, "version": conversation_version}


def read_running_workbench_execution(
    session, run_id: str, conversation_id: int, agent_id: int, user_id: str, tenant_id: str,
) -> dict | None:
    """Find the configuration of a scoped automation with a prepared projection."""
    run, task, conversation = AgentAutomationRun, AgentAutomationTask, ConversationRecord
    row = session.execute(select(
        task.runtime_snapshot, conversation.workbench_config, conversation.workbench_config_version,
    ).select_from(run).join(task, task.task_id == run.task_id).join(
        conversation, conversation.conversation_id == run.conversation_id,
    ).where(
        run.runtime_run_id == run_id, run.conversation_id == conversation_id,
        run.tenant_id == tenant_id, run.user_id == user_id, run.delete_flag == "N",
        run.status == "RUNNING", run.projection_message_index.is_not(None),
        run.user_message_id.is_not(None),
        task.conversation_id == conversation_id, task.agent_id == agent_id,
        task.tenant_id == tenant_id, task.user_id == user_id, task.delete_flag == "N",
        conversation.created_by == user_id, conversation.delete_flag == "N",
        conversation.workbench_config.is_not(None),
    )).one_or_none()
    return workbench_execution_config(*row) if row is not None else None


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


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


def _escape_like_pattern(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _task_list_conditions(
    tenant_id: str,
    user_id: str,
    status: Optional[str] = None,
    search: Optional[str] = None,
):
    conditions = [
        AgentAutomationTask.tenant_id == tenant_id,
        AgentAutomationTask.user_id == user_id,
        AgentAutomationTask.delete_flag == "N",
        AgentAutomationTask.status != "DELETED",
    ]
    if status:
        conditions.append(AgentAutomationTask.status == status)
    normalized_search = search.strip() if search else ""
    if normalized_search:
        pattern = f"%{_escape_like_pattern(normalized_search)}%"
        conditions.append(AgentAutomationTask.title.ilike(pattern, escape="\\"))
    return conditions


def list_tasks(
    tenant_id: str,
    user_id: str,
    status: Optional[str] = None,
    search: Optional[str] = None,
) -> List[Dict[str, Any]]:
    with get_db_session() as session:
        conditions = _task_list_conditions(tenant_id, user_id, status, search)
        rows = (
            session.execute(
                select(AgentAutomationTask).where(*conditions).order_by(desc(AgentAutomationTask.update_time))
            )
            .scalars()
            .all()
        )
        return [as_dict(row) for row in rows]


def list_tasks_paginated(
    tenant_id: str,
    user_id: str,
    status: Optional[str],
    search: Optional[str],
    page: int,
    page_size: int,
) -> Dict[str, Any]:
    with get_db_session() as session:
        conditions = _task_list_conditions(tenant_id, user_id, status, search)
        total = session.execute(select(func.count()).select_from(AgentAutomationTask).where(*conditions)).scalar_one()
        rows = (
            session.execute(
                select(AgentAutomationTask)
                .where(*conditions)
                .order_by(desc(AgentAutomationTask.update_time))
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
            .scalars()
            .all()
        )
        return {
            "items": [as_dict(row) for row in rows],
            "total": int(total or 0),
            "page": page,
            "page_size": page_size,
        }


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


def _update_unexpired_task(task_id: int, lock_owner: str, *conditions):
    """Apply the time fence only to rows produced after acquiring their locks."""
    locked_task = (
        select(AgentAutomationTask.task_id, AgentAutomationTask.lock_until)
        .where(
            AgentAutomationTask.task_id == task_id,
            AgentAutomationTask.lock_owner == lock_owner,
            AgentAutomationTask.delete_flag == "N",
            *conditions,
        )
        .with_for_update()
        .cte("locked_task")
        .prefix_with("MATERIALIZED", dialect="postgresql")
    )
    return update(AgentAutomationTask).where(
        AgentAutomationTask.task_id == locked_task.c.task_id,
        locked_task.c.lock_until > func.clock_timestamp(),
    )


def update_task_if_lock_owner(
    task_id: int,
    tenant_id: str,
    user_id: str,
    lock_owner: str,
    values: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    """Apply a scheduled-run result only while the caller owns the task lease."""
    data = add_update_tracking(
        {
            **values,
            "update_time": _utcnow(),
        },
        user_id,
    )
    with get_db_session() as session:
        task = session.execute(
            _update_unexpired_task(
                task_id,
                lock_owner,
                AgentAutomationTask.tenant_id == tenant_id,
                AgentAutomationTask.user_id == user_id,
            )
            .values(**data)
            .returning(AgentAutomationTask)
        ).scalar_one_or_none()
        return as_dict(task) if task else None


def soft_delete_task(task_id: int, tenant_id: str, user_id: str) -> bool:
    result = update_task(
        task_id,
        tenant_id,
        user_id,
        {
            "status": "DELETED",
            "delete_flag": "Y",
            "lock_owner": None,
            "lock_until": None,
        },
    )
    return result is not None


def soft_delete_task_by_conversation(conversation_id: int, user_id: str) -> int:
    with get_db_session() as session:
        result = session.execute(
            update(AgentAutomationTask)
            .where(
                AgentAutomationTask.conversation_id == conversation_id,
                AgentAutomationTask.user_id == user_id,
                AgentAutomationTask.delete_flag == "N",
            )
            .values(
                status="DELETED",
                delete_flag="Y",
                lock_owner=None,
                lock_until=None,
                update_time=_utcnow(),
                updated_by=user_id,
            )
        )
        return result.rowcount or 0


def pause_tasks_by_agent(agent_id: int, tenant_id: str, user_id: str) -> int:
    """Soft-pause active tasks bound to a deleted Agent, keeping their records.

    Uses the existing PAUSED_BY_SYSTEM lifecycle status so owners can still see
    the task history; scheduler leases are released so no occurrence fires.
    """
    with get_db_session() as session:
        result = session.execute(
            update(AgentAutomationTask)
            .where(
                AgentAutomationTask.agent_id == agent_id,
                AgentAutomationTask.tenant_id == tenant_id,
                AgentAutomationTask.delete_flag == "N",
                AgentAutomationTask.status == "ACTIVE",
            )
            .values(
                status="PAUSED_BY_SYSTEM",
                lock_owner=None,
                lock_until=None,
                update_time=_utcnow(),
                updated_by=user_id,
            )
        )
        return result.rowcount or 0


def create_proposal(proposal_data: Dict[str, Any], user_id: str) -> Dict[str, Any]:
    data = add_creation_tracking({**proposal_data, "delete_flag": "N"}, user_id)
    with get_db_session() as session:
        stmt = insert(AgentAutomationProposal).values(**data).returning(AgentAutomationProposal)
        proposal = session.execute(stmt).scalar_one()
        return as_dict(proposal)


def get_proposal(proposal_id: int, tenant_id: str, user_id: str) -> Optional[Dict[str, Any]]:
    with get_db_session() as session:
        proposal = session.execute(
            select(AgentAutomationProposal).where(
                AgentAutomationProposal.proposal_id == proposal_id,
                AgentAutomationProposal.tenant_id == tenant_id,
                AgentAutomationProposal.user_id == user_id,
                AgentAutomationProposal.delete_flag == "N",
            )
        ).scalar_one_or_none()
        return as_dict(proposal) if proposal else None


def list_confirmation_proposals(conversation_id: int, tenant_id: str, user_id: str) -> list[dict]:
    proposal = AgentAutomationProposal
    live_receipt = _owned_tasks(tenant_id, user_id).with_only_columns(AgentAutomationTask.task_id).where(
        AgentAutomationTask.task_id == proposal.confirmed_task_id,
        AgentAutomationTask.conversation_id == proposal.conversation_id,
    ).exists()
    statement = select(proposal.proposal_id, proposal.status, proposal.expires_at, proposal.confirmed_task_id).where(
        proposal.conversation_id == conversation_id,
        proposal.tenant_id == tenant_id,
        proposal.user_id == user_id,
        proposal.delete_flag == "N",
        proposal.status.in_([AutomationProposalStatus.PENDING, AutomationProposalStatus.EXPIRED])
        | ((proposal.status == AutomationProposalStatus.ACCEPTED) & live_receipt),
    ).order_by(proposal.proposal_id.desc())
    with get_db_session() as session:
        return [dict(row) for row in session.execute(statement).mappings()]


def create_task_from_proposal(task_data: dict, expected_proposal: dict, user_id: str) -> dict:
    """Serialize confirmation and commit its task and receipt together."""
    tenant_id = task_data["tenant_id"]
    proposal = AgentAutomationProposal
    with get_db_session() as session:
        row = session.scalar(select(proposal).where(
            proposal.proposal_id == expected_proposal["proposal_id"],
            proposal.conversation_id == task_data["conversation_id"],
            proposal.tenant_id == tenant_id,
            proposal.user_id == user_id,
            proposal.delete_flag == "N",
        ).with_for_update())
        if row is not None and row.status == AutomationProposalStatus.ACCEPTED and row.confirmed_task_id:
            task = get_task(row.confirmed_task_id, tenant_id, user_id, db_session=session)
            if task is not None:
                return task
        if row is None or row.status != AutomationProposalStatus.PENDING or row.expires_at <= _utcnow():
            raise AutomationNotFoundError("Automation proposal does not exist or is no longer pending.")
        # Card projection can link the private message IDs while confirmation is preparing.
        if any(
            row.proposed_task.get(key) != expected_proposal["proposed_task"].get(key)
            for key in row.proposed_task.keys() | expected_proposal["proposed_task"].keys()
            if not key.startswith("_")
        ):
            raise AutomationNotFoundError("Automation proposal changed. Review the current draft and confirm again.")

        task = create_task(task_data, user_id, db_session=session)
        row.status = AutomationProposalStatus.ACCEPTED.value
        row.confirmed_task_id = task["task_id"]
        row.update_time = _utcnow()
        row.updated_by = user_id
        return task


def get_proposal_by_source_message(
    source_message_id: int,
    tenant_id: str,
    user_id: str,
) -> Optional[Dict[str, Any]]:
    with get_db_session() as session:
        proposal = session.execute(
            select(AgentAutomationProposal).where(
                AgentAutomationProposal.source_message_id == source_message_id,
                AgentAutomationProposal.tenant_id == tenant_id,
                AgentAutomationProposal.user_id == user_id,
                AgentAutomationProposal.delete_flag == "N",
            )
        ).scalar_one_or_none()
        return as_dict(proposal) if proposal else None


def update_proposal_status(proposal_id: int, tenant_id: str, user_id: str, status: str) -> bool:
    with get_db_session() as session:
        result = session.execute(
            update(AgentAutomationProposal)
            .where(
                AgentAutomationProposal.proposal_id == proposal_id,
                AgentAutomationProposal.tenant_id == tenant_id,
                AgentAutomationProposal.user_id == user_id,
                AgentAutomationProposal.status == AutomationProposalStatus.PENDING,
                AgentAutomationProposal.delete_flag == "N",
            )
            .values(status=status, update_time=_utcnow(), updated_by=user_id)
        )
        return bool(result.rowcount)


def update_proposal_task(
    proposal_id: int,
    tenant_id: str,
    user_id: str,
    proposed_task: Dict[str, Any],
) -> bool:
    with get_db_session() as session:
        result = session.execute(
            update(AgentAutomationProposal)
            .where(
                AgentAutomationProposal.proposal_id == proposal_id,
                AgentAutomationProposal.tenant_id == tenant_id,
                AgentAutomationProposal.user_id == user_id,
                AgentAutomationProposal.delete_flag == "N",
            )
            .values(
                proposed_task=proposed_task,
                update_time=_utcnow(),
                updated_by=user_id,
            )
        )
        return bool(result.rowcount)


def link_proposal_message_unit(
    proposal_id: int,
    tenant_id: str,
    user_id: str,
    message_id: int,
    unit_id: int,
) -> bool:
    """Link a proposal to the assistant unit that rendered its confirmation card."""
    with get_db_session() as session:
        proposal = session.execute(
            select(AgentAutomationProposal).where(
                AgentAutomationProposal.proposal_id == proposal_id,
                AgentAutomationProposal.tenant_id == tenant_id,
                AgentAutomationProposal.user_id == user_id,
                AgentAutomationProposal.delete_flag == "N",
            )
        ).scalar_one_or_none()
        if proposal is None:
            return False
        proposed_task = dict(proposal.proposed_task or {})
        proposed_task["_conversation_message_id"] = message_id
        proposed_task["_conversation_unit_id"] = unit_id
        proposal.proposed_task = proposed_task
        proposal.update_time = _utcnow()
        proposal.updated_by = user_id
        return True


def update_proposal(
    proposal_id: int,
    tenant_id: str,
    user_id: str,
    proposed_task: Dict[str, Any],
    capability_resolution: Dict[str, Any],
    expected_status: str,
) -> bool:
    with get_db_session() as session:
        result = session.execute(
            update(AgentAutomationProposal)
            .where(
                AgentAutomationProposal.proposal_id == proposal_id,
                AgentAutomationProposal.tenant_id == tenant_id,
                AgentAutomationProposal.user_id == user_id,
                AgentAutomationProposal.status == expected_status,
                AgentAutomationProposal.delete_flag == "N",
            )
            .values(
                proposed_task=proposed_task,
                capability_resolution=capability_resolution,
                update_time=_utcnow(),
                updated_by=user_id,
            )
        )
        return bool(result.rowcount)


def create_run(run_data: Dict[str, Any], user_id: str, db_session=None) -> Dict[str, Any]:
    data = add_creation_tracking({**run_data, "delete_flag": "N"}, user_id)
    with get_db_session(db_session) as session:
        stmt = insert(AgentAutomationRun).values(**data).returning(AgentAutomationRun)
        run = session.execute(stmt).scalar_one()
        return as_dict(run)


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


def get_run_by_runtime_id(
    runtime_run_id: str, tenant_id: str, user_id: str, *, conversation_id: int,
) -> Optional[Dict[str, Any]]:
    with get_db_session() as session:
        run = session.execute(select(AgentAutomationRun).where(
            AgentAutomationRun.runtime_run_id == runtime_run_id, AgentAutomationRun.tenant_id == tenant_id,
            AgentAutomationRun.user_id == user_id, AgentAutomationRun.conversation_id == conversation_id,
            AgentAutomationRun.delete_flag == "N",
        )).scalar_one_or_none()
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


def soft_delete_run(
    run_id: int,
    tenant_id: str,
    user_id: str,
    expected_statuses: List[str],
) -> Optional[Dict[str, Any]]:
    with get_db_session() as session:
        run = session.execute(
            update(AgentAutomationRun)
            .where(
                AgentAutomationRun.run_id == run_id,
                AgentAutomationRun.tenant_id == tenant_id,
                AgentAutomationRun.user_id == user_id,
                AgentAutomationRun.status.in_(expected_statuses),
                AgentAutomationRun.delete_flag == "N",
            )
            .values(
                delete_flag="Y",
                update_time=_utcnow(),
                updated_by=user_id,
            )
            .returning(AgentAutomationRun)
        ).scalar_one_or_none()
        return as_dict(run) if run else None


def cancel_runs_by_conversation(conversation_id: int, user_id: str, tenant_id: str, reason: str) -> int:
    with get_db_session() as session:
        result = session.execute(
            update(AgentAutomationRun)
            .where(
                AgentAutomationRun.conversation_id == conversation_id,
                AgentAutomationRun.user_id == user_id,
                AgentAutomationRun.tenant_id == tenant_id,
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
        )
        return result.rowcount or 0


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


def has_started_scheduled_occurrence(
    session, task_id: int, tenant_id: str, user_id: str, scheduled_fire_at: datetime,
) -> bool:
    """Check the committed prompt marker, even when the run was hidden from history."""
    occurrence = select(AgentAutomationRun.run_id).where(
        AgentAutomationRun.task_id == task_id,
        AgentAutomationRun.tenant_id == tenant_id,
        AgentAutomationRun.user_id == user_id,
        AgentAutomationRun.scheduled_fire_at == scheduled_fire_at,
        AgentAutomationRun.trigger_type == "SCHEDULED",
        AgentAutomationRun.user_message_id.is_not(None),
    )
    return session.scalar(select(occurrence.exists())) is True


def _run_history_order():
    return (
        func.coalesce(AgentAutomationRun.actual_fire_at, AgentAutomationRun.started_at,
                      AgentAutomationRun.create_time).desc(),
        AgentAutomationRun.run_id.desc(),
    )


def list_runs(task_id: int, tenant_id: str, user_id: str, limit: int = 50) -> List[Dict[str, Any]]:
    with get_db_session() as session:
        rows = (
            session.execute(
                select(AgentAutomationRun)
                .where(
                    AgentAutomationRun.task_id == task_id,
                    AgentAutomationRun.tenant_id == tenant_id,
                    AgentAutomationRun.user_id == user_id,
                    AgentAutomationRun.delete_flag == "N",
                )
                .order_by(*_run_history_order())
                .limit(limit)
            )
            .scalars()
            .all()
        )
        return [as_dict(row) for row in rows]


def list_runs_paginated(
    task_id: int,
    tenant_id: str,
    user_id: str,
    page: int,
    page_size: int,
) -> Dict[str, Any]:
    conditions = [
        AgentAutomationRun.task_id == task_id,
        AgentAutomationRun.tenant_id == tenant_id,
        AgentAutomationRun.user_id == user_id,
        AgentAutomationRun.delete_flag == "N",
    ]
    with get_db_session() as session:
        total = session.execute(select(func.count()).select_from(AgentAutomationRun).where(*conditions)).scalar_one()
        rows = (
            session.execute(
                select(AgentAutomationRun)
                .where(*conditions)
                .order_by(*_run_history_order())
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
            .scalars()
            .all()
        )
        return {
            "items": [as_dict(row) for row in rows],
            "total": int(total or 0),
            "page": page,
            "page_size": page_size,
        }


def get_active_run_task_ids(task_ids: List[int], tenant_id: str, user_id: str) -> set[int]:
    """Return task IDs that currently have a queued or running execution."""
    if not task_ids:
        return set()
    with get_db_session() as session:
        rows = (
            session.execute(
                select(AgentAutomationRun.task_id)
                .where(
                    AgentAutomationRun.task_id.in_(task_ids),
                    AgentAutomationRun.tenant_id == tenant_id,
                    AgentAutomationRun.user_id == user_id,
                    AgentAutomationRun.status.in_(["QUEUED", "RUNNING"]),
                    AgentAutomationRun.delete_flag == "N",
                )
                .distinct()
            )
            .scalars()
            .all()
        )
        return {int(task_id) for task_id in rows}


def list_active_runtime_run_ids(conversation_id: int, user_id: str, tenant_id: str) -> list[str]:
    with get_db_session() as session:
        return list(session.scalars(select(AgentAutomationRun.runtime_run_id).where(
            AgentAutomationRun.conversation_id == conversation_id,
            AgentAutomationRun.tenant_id == tenant_id,
            AgentAutomationRun.user_id == user_id,
            AgentAutomationRun.status.in_(["QUEUED", "RUNNING"]),
            AgentAutomationRun.delete_flag == "N",
            AgentAutomationRun.runtime_run_id.is_not(None),
        )))


def has_active_run_for_conversation(conversation_id: int, user_id: str, tenant_id: str) -> bool:
    with get_db_session() as session:
        run = session.execute(
            select(AgentAutomationRun.run_id)
            .where(
                AgentAutomationRun.conversation_id == conversation_id,
                AgentAutomationRun.user_id == user_id,
                AgentAutomationRun.tenant_id == tenant_id,
                AgentAutomationRun.status.in_(["QUEUED", "RUNNING"]),
                AgentAutomationRun.delete_flag == "N",
            )
            .limit(1)
        ).scalar_one_or_none()
        return run is not None


def list_pending_projections(after_run_id: int, limit: int) -> list[dict]:
    run, task = AgentAutomationRun, AgentAutomationTask
    with get_db_session() as session:
        rows = session.scalars(
            select(run).join(task, task.task_id == run.task_id).where(
                run.run_id > after_run_id,
                run.projection_message_index.is_not(None),
                run.delete_flag == "N",
                task.delete_flag == "N",
                task.tenant_id == run.tenant_id,
                task.user_id == run.user_id,
                task.conversation_id == run.conversation_id,
                (run.trigger_type != "SCHEDULED") | task.lock_until.is_(None) | (task.lock_until <= func.now()),
            ).order_by(run.run_id).limit(limit)
        )
        return [as_dict(row) for row in rows]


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


def claim_due_tasks(instance_id: str, batch_size: int, lease_seconds: float) -> List[Dict[str, Any]]:
    sql = text("""
        WITH due AS (
            SELECT task_id
            FROM nexent.agent_automation_task_t AS task
            WHERE task.delete_flag = 'N'
              AND task.status = 'ACTIVE'
              AND task.next_fire_at <= now()
              AND (task.lock_until IS NULL OR task.lock_until < now())
              AND NOT EXISTS (
                  SELECT 1 FROM nexent.agent_automation_run_t AS pending
                  WHERE pending.task_id = task.task_id AND pending.delete_flag = 'N'
                    AND pending.projection_message_index IS NOT NULL
              )
            ORDER BY task.next_fire_at ASC
            LIMIT :batch_size
            FOR UPDATE SKIP LOCKED
        ), claimed AS (
            UPDATE nexent.agent_automation_task_t AS task
            SET lock_owner = :instance_id,
                lock_until = now() + (:lease_seconds * interval '1 second'),
                update_time = now()
            FROM due
            WHERE task.task_id = due.task_id
            RETURNING task.*
        ), orphaned_runs AS (
            UPDATE nexent.agent_automation_run_t AS run
            SET status = 'TIMEOUT',
                error_code = 'AUTOMATION_LEASE_EXPIRED',
                error_message = 'The previous scheduler lease expired before the run completed.',
                finished_at = now(),
                update_time = now()
            WHERE run.task_id IN (SELECT task_id FROM claimed)
              AND run.trigger_type = 'SCHEDULED'
              AND run.status IN ('QUEUED', 'RUNNING')
              AND run.delete_flag = 'N'
              AND run.projection_message_index IS NULL
            RETURNING run.run_id
        )
        SELECT claimed.*
        FROM claimed
        WHERE (SELECT count(*) FROM orphaned_runs) >= 0
    """)
    with get_db_session() as session:
        rows = session.execute(
            sql,
            {
                "instance_id": instance_id,
                "batch_size": batch_size,
                "lease_seconds": lease_seconds,
            },
        ).fetchall()
        return [dict(row._mapping) for row in rows]


def release_task_lock(task_id: int, lock_owner: Optional[str] = None) -> bool:
    conditions = [AgentAutomationTask.task_id == task_id]
    if lock_owner:
        conditions.append(AgentAutomationTask.lock_owner == lock_owner)
    with get_db_session() as session:
        result = session.execute(
            update(AgentAutomationTask)
            .where(*conditions)
            .values(lock_owner=None, lock_until=None, update_time=_utcnow())
        )
        return bool(result.rowcount)


def renew_task_lock(task_id: int, lock_owner: str, lease_seconds: float) -> bool:
    with get_db_session() as session:
        renewed_task_id = session.execute(
            _update_unexpired_task(task_id, lock_owner, AgentAutomationTask.status == "ACTIVE")
            .values(
                lock_until=func.clock_timestamp() + timedelta(seconds=lease_seconds),
                update_time=func.clock_timestamp(),
            )
            .returning(AgentAutomationTask.task_id)
        ).scalar_one_or_none()
        return renewed_task_id is not None


def recover_orphaned_runs(*, db_session=None) -> int:
    """Finish executing runs after their Runtime processes have stopped.

    Queued runs are intentionally preserved so the existing scheduler can
    consume work that never began. Once every Runtime has stopped, persisted
    RUNNING rows are orphaned even when their leases have not expired yet.
    """
    sql = text("""
        UPDATE nexent.agent_automation_run_t
        SET status = 'TIMEOUT',
            error_code = 'AUTOMATION_LEASE_EXPIRED',
            error_message = 'The scheduler stopped before the run completed.',
            finished_at = now(),
            update_time = now()
        WHERE delete_flag = 'N'
          AND status = 'RUNNING'
          AND projection_message_index IS NULL
    """)
    with get_db_session(db_session) as session:
        result = session.execute(sql)
        return result.rowcount or 0


def release_all_task_locks(*, db_session=None) -> int:
    """Release scheduler leases after every Runtime in the data domain has stopped."""
    with get_db_session(db_session) as session:
        result = session.execute(
            update(AgentAutomationTask)
            .where(
                AgentAutomationTask.delete_flag == "N",
                AgentAutomationTask.lock_owner.is_not(None),
            )
            .values(lock_owner=None, lock_until=None, update_time=_utcnow())
        )
        return result.rowcount or 0


def release_expired_locks() -> int:
    with get_db_session() as session:
        result = session.execute(
            update(AgentAutomationTask)
            .where(
                AgentAutomationTask.delete_flag == "N",
                AgentAutomationTask.lock_until.is_not(None),
                AgentAutomationTask.lock_until < func.now(),
            )
            .values(lock_owner=None, lock_until=None, update_time=_utcnow())
        )
        return result.rowcount or 0
