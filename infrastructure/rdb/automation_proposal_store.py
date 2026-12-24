# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Tenant-owned reads and inserts for durable automation proposals."""

from datetime import datetime, timezone
from typing import Any, Dict, Optional

from sqlalchemy import insert, select, update

from contracts.agent.automation import AutomationProposalStatus, ScheduleTrigger
from contracts.errors.exceptions import AutomationNotFoundError
from infrastructure.rdb.audit_fields import add_creation_tracking
from infrastructure.rdb.automation_execution import _owned_tasks, create_task, get_task
from infrastructure.rdb.automation_ownership import AgentAutomationTask
from infrastructure.rdb.automation_proposal import AgentAutomationProposal
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.orm import as_dict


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


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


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
        now = _utcnow()
        if row is not None and (row.status == AutomationProposalStatus.EXPIRED or (
            row.status == AutomationProposalStatus.PENDING and row.expires_at <= now
        )):
            raise AutomationNotFoundError.expired_proposal()
        if row is None or row.status != AutomationProposalStatus.PENDING:
            raise AutomationNotFoundError("Automation proposal does not exist or is no longer pending.")
        # Card projection can link the private message IDs while confirmation is preparing.
        if any(
            row.proposed_task.get(key) != expected_proposal["proposed_task"].get(key)
            for key in row.proposed_task.keys() | expected_proposal["proposed_task"].keys()
            if not key.startswith("_")
        ):
            raise AutomationNotFoundError("Automation proposal changed. Review the current draft and confirm again.")

        if task_data.get("schedule_mode") == "ONCE":
            ScheduleTrigger.model_validate(task_data["schedule_config"]).ensure_future_once(now)
        task = create_task(task_data, user_id, db_session=session)
        row.status = AutomationProposalStatus.ACCEPTED.value
        row.confirmed_task_id = task["task_id"]
        row.update_time = _utcnow()
        row.updated_by = user_id
        return task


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
