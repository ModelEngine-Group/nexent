# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Shared storage operations for a staged conversation turn."""

from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import func, select, update

from contracts.agentos import AgentRunReference
from contracts.constants.environment import ENABLE_AGENT_WORKBENCH
from contracts.conversation import MessageSource
from contracts.errors.exceptions import WorkbenchError
from infrastructure.rdb.agent_admission import AdmissionScopeError, ConversationRunAdmission
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.conversation_projection_receipt import ConversationProjectionReceipt
from infrastructure.rdb.conversation_record import ConversationMessage, ConversationMessageUnit, ConversationRecord
from infrastructure.rdb.conversation_state import tenant_membership_matches


@dataclass(frozen=True)
class PreparedTurn:
    reference: AgentRunReference
    user_id: str
    tenant_id: str
    message_index: int
    assistant_message_id: int | None
    staged_at: datetime
    memory_agent_id: int | None = None
    message_source: MessageSource = MessageSource.CHAT


@dataclass(frozen=True)
class LegacyResumeReceipt:
    run_id: str
    assistant_message_id: int
    status: str


@dataclass(frozen=True)
class LegacyTerminalMessage:
    assistant_message_id: int
    status: str


NO_ASSISTANT_MESSAGE = "no_assistant_message"
_TERMINAL_RESUME_STATUSES = ("completed", "failed", "stopped")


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


def prepared_turn_view(row, session, *, message_index=None):
    source = (row.prepared_user_turn or {}).get("source_user_message_source")
    if source is None and row.prepared_assistant_id is not None:
        message = ConversationMessage
        source = session.scalar(select(message.message_source).where(
            message.message_id == row.prepared_assistant_id, message.conversation_id == row.conversation_id,
            message.created_by == row.created_by, message.message_role == "assistant", message.delete_flag == "N",
        ))
    return PreparedTurn(
        AgentRunReference(conversation_id=row.conversation_id, run_id=row.run_id),
        row.created_by, row.tenant_id,
        row.prepared_message_index if message_index is None else message_index, row.prepared_assistant_id,
        row.update_time.replace(tzinfo=timezone.utc) if row.update_time.tzinfo is None else row.update_time,
        (row.prepared_user_turn or {}).get("memory_agent_id"),
        MessageSource(source or "CHAT"),
    )


def pending_for_conversation(session, conversation_id, user_id, tenant_id):
    admission = ConversationRunAdmission
    return session.scalar(pending_prepared_turn(
        admission.conversation_id == conversation_id,
        admission.created_by == user_id, admission.tenant_id == tenant_id,
    ).limit(1))


def _latest_message_id(conversation_id):
    message = ConversationMessage
    return select(message.message_id).where(
        message.conversation_id == conversation_id, message.delete_flag == "N",
    ).order_by(message.message_index.desc(), message.message_id.desc()).limit(1).correlate(None).scalar_subquery()


def cursorless_resume_in_session(
    session, conversation_id: int, user_id: str, tenant_id: str,
) -> PreparedTurn | LegacyResumeReceipt | LegacyTerminalMessage | str | None:
    """Read the latest turn after the caller validates and locks the conversation."""
    admission, message = ConversationRunAdmission, ConversationMessage
    row = pending_for_conversation(session, conversation_id, user_id, tenant_id)
    if row is not None:
        return prepared_turn_view(row, session)

    # Inspect the latest message before filtering so an earlier assistant cannot mask a newer turn.
    terminal = session.scalar(select(message.status).join(
        admission, admission.prepared_assistant_id == message.message_id,
    ).where(
        message.message_id == _latest_message_id(conversation_id), message.created_by == user_id,
        message.message_role == "assistant", message.streaming_owner == "management",
        message.status.in_(_TERMINAL_RESUME_STATUSES),
        admission.conversation_id == conversation_id, admission.created_by == user_id,
        admission.tenant_id == tenant_id, admission.delete_flag == "N",
        admission.status == "admitted", admission.prepared_message_index.is_(None),
    ).limit(1))
    if terminal is not None:
        return terminal

    receipt = ConversationProjectionReceipt
    legacy_message = (
        message.message_id == _latest_message_id(conversation_id), message.created_by == user_id,
        message.message_role == "assistant", message.streaming_owner.is_distinct_from("management"),
        message.status.in_(_TERMINAL_RESUME_STATUSES),
    )
    legacy = session.execute(select(receipt.run_id, message.message_id, message.status).join(
        message, message.message_id == receipt.message_id,
    ).where(
        *legacy_message, receipt.created_by == user_id,
        receipt.tenant_id == tenant_id, receipt.delete_flag == "N",
    ).limit(2)).all()
    if len(legacy) == 1:
        return LegacyResumeReceipt(*legacy[0])
    if not legacy:
        terminal_message = session.execute(select(message.message_id, message.status).where(*legacy_message)).one_or_none()
        if terminal_message is not None:
            return LegacyTerminalMessage(*terminal_message)
    assistant = session.scalar(select(message.message_id).where(
        message.conversation_id == conversation_id, message.delete_flag == "N", message.message_role == "assistant",
    ).limit(1))
    return NO_ASSISTANT_MESSAGE if assistant is None else None




def legacy_resume_index_in_session(session, conversation_id: int, message_id: int, user_id: str) -> int | None:
    """Read the last unit of the latest legacy assistant in an owned conversation."""
    message, unit = ConversationMessage, ConversationMessageUnit
    current = session.scalar(select(message.message_id).where(
        message.message_id == message_id, message.message_id == _latest_message_id(conversation_id),
        message.created_by == user_id, message.message_role == "assistant",
        message.streaming_owner.is_distinct_from("management"),
    ))
    if current is None:
        return None
    last = session.scalar(select(func.max(unit.unit_index)).where(
        unit.message_id == message_id, unit.conversation_id == conversation_id, unit.delete_flag == "N",
    ))
    return -1 if last is None else last




def read_cursorless_resume(conversation_id: int, user_id: str, tenant_id: str):
    with get_db_session() as session:
        if not tenant_membership_matches(session, user_id, tenant_id):
            raise AdmissionScopeError
        conversation = owned_conversation(session, conversation_id, user_id, lock=True)
        if conversation is None:
            raise AdmissionScopeError
        if not ENABLE_AGENT_WORKBENCH and conversation.workbench_config:
            raise WorkbenchError("WORKBENCH_DISABLED", status_code=404)
        return cursorless_resume_in_session(session, conversation_id, user_id, tenant_id)


def read_legacy_resume_index(conversation_id: int, message_id: int, user_id: str, tenant_id: str) -> int | None:
    with get_db_session() as session:
        if not tenant_membership_matches(session, user_id, tenant_id):
            raise AdmissionScopeError
        if owned_conversation(session, conversation_id, user_id) is None:
            raise AdmissionScopeError
        return legacy_resume_index_in_session(session, conversation_id, message_id, user_id)
