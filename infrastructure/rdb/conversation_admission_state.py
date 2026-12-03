# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Shared storage operations for a staged conversation turn."""

from sqlalchemy import func, select, update

from contracts.agentos import AgentRunReference
from infrastructure.rdb.agent_admission import AdmissionScopeError, ConversationRunAdmission
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.conversation_record import ConversationMessage, ConversationRecord
from infrastructure.rdb.conversation_state import tenant_membership_matches


def owned_conversation(session, conversation_id, user_id, *, lock=False):
    """Find a live conversation for an actor whose tenant membership has been verified."""
    statement = select(ConversationRecord).where(
        ConversationRecord.conversation_id == conversation_id,
        ConversationRecord.created_by == user_id,
        ConversationRecord.delete_flag == "N",
    )
    return session.scalar(statement.with_for_update() if lock else statement)


def next_message_index_in_session(session, conversation_id):
    last = session.scalar(select(func.max(ConversationMessage.message_index)).where(
        ConversationMessage.conversation_id == conversation_id, ConversationMessage.delete_flag == "N",
    ))
    return 0 if last is None else 2 * (last // 2 + 1)


def pending_prepared_turn(*conditions):
    admission = ConversationRunAdmission
    return select(admission).where(
        admission.prepared_message_index.is_not(None), admission.delete_flag == "N", *conditions,
    )


def prepared_turn_scope(reference: AgentRunReference, user_id: str, tenant_id: str):
    admission = ConversationRunAdmission
    return (
        admission.run_id == reference.run_id, admission.conversation_id == reference.conversation_id,
        admission.created_by == user_id, admission.tenant_id == tenant_id, admission.delete_flag == "N",
    )


def close_prepared_turn(
    session, conversation, reference: AgentRunReference, user_id: str, tenant_id: str,
    *, failure_status: str | None = None, only_unconfirmed: bool = False,
) -> None:
    """Close the exact turn after the caller has locked the scoped conversation."""
    conversation_id = reference.conversation_id
    row = session.scalar(pending_prepared_turn(*prepared_turn_scope(reference, user_id, tenant_id)).with_for_update())
    if row is None or (only_unconfirmed and row.prepared_assistant_id is not None):
        return
    if row.prepared_assistant_id is None:
        row.status = "rejected"
        row.journal_available = False
        if (conversation is not None and (row.prepared_user_turn or {}).get("new_conversation")
                and next_message_index_in_session(session, conversation_id) == 0):
            conversation.delete_flag = "Y"
            conversation.updated_by = user_id
            row.conversation_id = None
    elif failure_status is not None and conversation is not None:
        message = ConversationMessage
        session.execute(update(message).where(
            message.message_id == row.prepared_assistant_id, message.conversation_id == conversation_id,
            message.created_by == user_id, message.message_role == "assistant",
            message.streaming_owner == "management", message.status == "streaming", message.delete_flag == "N",
        ).values(status=failure_status, updated_by=user_id, update_time=func.now()))
    memory_context = row.prepared_user_turn or {}
    row.prepared_user_turn = {
        key: memory_context[key] for key in (
            "omitted_user_query", "memory_agent_id", "background_run", "source_user_message_source",
        ) if key in memory_context
    } if (row.prepared_assistant_id is not None and "omitted_user_query" in memory_context
          and memory_context.get("memory_agent_id") is not None) else None
    row.prepared_automation_context = None
    row.prepared_message_index = None


def reject_unconfirmed_turn(reference: AgentRunReference, user_id: str, tenant_id: str) -> None:
    """Release an owned staging record that Runtime definitively refused to admit."""
    with get_db_session() as session:
        if not tenant_membership_matches(session, user_id, tenant_id):
            raise AdmissionScopeError
        conversation = owned_conversation(session, reference.conversation_id, user_id, lock=True)
        if conversation is None:
            raise AdmissionScopeError
        close_prepared_turn(session, conversation, reference, user_id, tenant_id, only_unconfirmed=True)
