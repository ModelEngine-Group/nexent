# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Release a hosted version pin while retaining readable conversation history."""

from sqlalchemy import select

from infrastructure.rdb.agent_execution import (
    ACTIVE,
    ActiveExecutionError,
    AgentExecution,
    _owned_conversation,
)
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.hosted_runtime import HostedSession


def hosted_session_status(tenant_id, user_id, agent_id, conversation_id, *, archive=False):
    with get_db_session() as session:
        if not _owned_conversation(session, conversation_id, user_id, tenant_id, lock=archive):
            raise KeyError("Hosted conversation unavailable")
        query = select(HostedSession).where(HostedSession.conversation_id == conversation_id,
                                            HostedSession.agent_id == agent_id, HostedSession.tenant_id == tenant_id,
                                            HostedSession.created_by == user_id)
        pin = session.scalar(query.with_for_update() if archive else query)
        if pin is None:
            raise KeyError("Hosted conversation unavailable")
        if archive and pin.delete_flag == "N":
            active = session.scalar(select(AgentExecution.run_id).where(
                AgentExecution.tenant_id == tenant_id, AgentExecution.conversation_id == conversation_id,
                AgentExecution.status.in_(ACTIVE), AgentExecution.delete_flag == "N").limit(1))
            if pin.pending_message_id or active:
                raise ActiveExecutionError("Hosted conversation is active")
            pin.delete_flag, pin.updated_by = "Y", user_id
        return {"conversation_id": conversation_id, "status": "archived" if pin.delete_flag == "Y" else "active"}
