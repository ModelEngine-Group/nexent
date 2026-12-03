# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Read and checkpoint Creator conversation state without a service dependency."""

from sqlalchemy import func, insert, select, update

from infrastructure.rdb.audit_fields import add_creation_tracking, add_update_tracking
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.conversation_message_write import touch_conversation_activity
from infrastructure.rdb.conversation_record import ConversationMessage, ConversationMessageUnit, ConversationRecord
from infrastructure.rdb.conversation_state import tenant_membership_matches
from infrastructure.rdb.orm import as_dict


def checkpoint_creator_message(
    message_id: int, conversation_id: int, user_id: str,
    units: list[dict], content: str, status: str = "streaming", *, tenant_id: str | None = None,
    sessions=get_db_session,
) -> None:
    """Append an owned creator checkpoint and its status in one transaction."""
    if status not in {"streaming", "completed", "failed", "stopped"}:
        raise ValueError("Invalid creator checkpoint status")
    with sessions() as session:
        if tenant_id is not None and not tenant_membership_matches(session, user_id, tenant_id):
            raise ValueError("Conversation does not exist or is not accessible")
        owned = session.scalar(select(ConversationRecord.conversation_id).where(
            ConversationRecord.conversation_id == conversation_id,
            ConversationRecord.created_by == user_id,
            ConversationRecord.delete_flag == "N",
        ).with_for_update())
        if owned is None:
            raise ValueError("Conversation does not exist or is not accessible")
        parent = session.scalar(select(ConversationMessage).where(
            ConversationMessage.message_id == message_id,
            ConversationMessage.conversation_id == conversation_id,
            ConversationMessage.message_role == "assistant",
            ConversationMessage.created_by == user_id,
            ConversationMessage.delete_flag == "N",
        ).with_for_update())
        if parent is None or parent.status != "streaming":
            raise ValueError("Creator message is not an owned active stream")
        if units:
            session.execute(insert(ConversationMessageUnit), [add_creation_tracking({
                "message_id": message_id, "conversation_id": conversation_id,
                "unit_index": unit["unit_index"], "unit_type": unit["unit_type"],
                "unit_content": unit["unit_content"], "unit_status": "completed",
                "tool_call_id": unit.get("tool_call_id"),
                "invocation_id": unit.get("invocation_id"), "delete_flag": "N",
            }, user_id) for unit in units])
        session.execute(update(ConversationMessage).where(
            ConversationMessage.message_id == message_id,
        ).values(**add_update_tracking({
            "message_content": content, "status": status,
            "update_time": func.current_timestamp(),
        }, user_id)))
        if status != "streaming":
            touch_conversation_activity(session, conversation_id, user_id)


def _owned(session, conversation_id, user_id, tenant_id):
    if not tenant_membership_matches(session, user_id, tenant_id):
        return None
    return session.scalar(select(ConversationRecord).where(
        ConversationRecord.conversation_id == conversation_id,
        ConversationRecord.created_by == user_id, ConversationRecord.delete_flag == "N",
    ))


def read_creator_history(conversation_id: int, user_id: str, tenant_id: str, agent_id: int) -> dict | None:
    """Read only the Creator executor's owned messages and structured cards."""
    message, unit = ConversationMessage, ConversationMessageUnit
    with get_db_session() as session:
        conversation = _owned(session, conversation_id, user_id, tenant_id)
        if conversation is None or conversation.agent_id != agent_id:
            return None
        messages = session.execute(select(
            message.message_id, message.message_index, message.message_role.label("role"),
            message.message_content, message.minio_files, message.status,
        ).where(
            message.conversation_id == conversation_id, message.delete_flag == "N",
        ).order_by(message.message_index, message.message_id)).mappings()
        records = {row["message_id"]: {**row, "units": []} for row in messages}
        if records:
            cards = session.execute(select(unit.message_id, unit.unit_type, unit.unit_content).where(
                unit.conversation_id == conversation_id, unit.message_id.in_(records), unit.delete_flag == "N",
                unit.unit_type == "nl2a",
            ).order_by(unit.unit_index, unit.unit_id)).mappings()
            for card in cards:
                records[card["message_id"]]["units"].append(dict(card))
        return {**as_dict(conversation), "message_records": list(records.values())}


def read_creator_message_units(message_id: int, conversation_id: int, user_id: str, tenant_id: str) -> list[dict]:
    message, unit = ConversationMessage, ConversationMessageUnit
    with get_db_session() as session:
        if _owned(session, conversation_id, user_id, tenant_id) is None:
            raise PermissionError("Conversation is not accessible")
        rows = session.scalars(select(unit).join(message, message.message_id == unit.message_id).where(
            message.message_id == message_id, message.conversation_id == conversation_id,
            message.created_by == user_id, message.message_role == "assistant", message.delete_flag == "N",
            unit.conversation_id == conversation_id, unit.delete_flag == "N",
        ).order_by(unit.unit_index, unit.unit_id))
        return [as_dict(row) for row in rows]
