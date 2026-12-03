# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Tenant-owned reads and inserts for durable automation proposals."""

from typing import Any, Dict, Optional

from sqlalchemy import insert, select

from contracts.automation import AutomationProposalStatus
from infrastructure.rdb.audit_fields import add_creation_tracking
from infrastructure.rdb.automation_execution import _owned_tasks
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
