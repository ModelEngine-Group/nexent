# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Derive history routing from public executor identity without changing configuration."""

from sqlalchemy import and_, exists, or_, select

from contracts.constants.constants import ASSET_OWNER_TENANT_ID
from management.db.agent.models import AgentInfo
from management.db.conversation.models import ConversationRecord


def _public_identity_filters():
    return (
        AgentInfo.agent_id == ConversationRecord.agent_id,
        AgentInfo.version_no == 0,
        AgentInfo.tenant_id == ASSET_OWNER_TENANT_ID,
        AgentInfo.agent_origin == "SYSTEM",
        AgentInfo.delete_flag == "N",
    )


def executor_system_key():
    """Expose only the public executor's key for an already owner-scoped history row."""
    return (
        select(AgentInfo.system_key)
        .where(*_public_identity_filters())
        .correlate(ConversationRecord)
        .limit(1)
        .scalar_subquery()
    )


def _has_public_executor(system_key_filter):
    return exists(
        select(1).where(*_public_identity_filters(), system_key_filter)
        .correlate(ConversationRecord)
    )


def is_workbench_history():
    """Classify configured and creator histories outside ordinary Agent chat."""
    creator = _has_public_executor(AgentInfo.system_key.in_(("nl2agent_main", "nl2skill_main")))
    return or_(ConversationRecord.workbench_config.is_not(None), creator)


def is_standalone_nl2agent_history():
    """Identify NL2Agent conversations created without Workbench configuration."""
    return and_(
        ConversationRecord.workbench_config.is_(None),
        _has_public_executor(AgentInfo.system_key == "nl2agent_main"),
    )
