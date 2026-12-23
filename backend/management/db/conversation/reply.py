# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Conversation-owner consent and reply feedback, serialized on the affected record."""

from sqlalchemy import func, select

from contracts.conversation.messages import OpinionRequest
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.conversation_record import ConversationMessage, ConversationRecord
from infrastructure.rdb.conversation_state import tenant_membership_matches


def apply_switch(conversation, enabled: bool, expected_epoch: int, user_id: str) -> dict:
    if enabled != conversation.online_evolution_enabled:
        if expected_epoch != conversation.online_evolution_epoch:
            raise AppException(ErrorCode.CHAT_METADATA_VERSION_CONFLICT, "Conversation consent changed",
                               details={"reason": "epoch_changed"})
        conversation.online_evolution_enabled = enabled
        conversation.online_evolution_epoch += 1
        conversation.updated_by = user_id
        conversation.update_time = func.now()
    return {"conversation_id": conversation.conversation_id, "enabled": enabled,
            "epoch": conversation.online_evolution_epoch}


def update_switch(conversation_id: int, enabled: bool, expected_epoch: int, user_id: str, tenant_id: str) -> dict:
    with get_db_session() as session:
        conversation = session.scalar(select(ConversationRecord).where(
            ConversationRecord.conversation_id == conversation_id,
            ConversationRecord.created_by == user_id,
            ConversationRecord.delete_flag == "N",
        ).with_for_update())
        if conversation is None or not tenant_membership_matches(session, user_id, tenant_id):
            raise AppException(ErrorCode.COMMON_RESOURCE_NOT_FOUND, "Conversation not found",
                               details={"reason": "conversation_not_found"})
        if conversation.target or (conversation.workbench_config or {}).get("mode") in {"skill_create", "agent_create"}:
            raise AppException(ErrorCode.CHAT_METADATA_INVALID, "Only business conversations support online analysis",
                               details={"reason": "not_business_conversation"})
        return apply_switch(conversation, enabled, expected_epoch, user_id)


def change_opinion(reply, request: OpinionRequest, user_id: str) -> bool:
    if request.reply_revision is not None and request.reply_revision != reply.reply_revision:
        raise AppException(ErrorCode.CHAT_METADATA_VERSION_CONFLICT, "Reply changed",
                           details={"reason": "reply_changed"})
    if request.feedback_revision is not None and request.feedback_revision != reply.feedback_revision:
        raise AppException(ErrorCode.CHAT_METADATA_VERSION_CONFLICT, "Feedback changed",
                           details={"reason": "feedback_changed"})
    comment = None
    if request.opinion:
        if "comment" in request.model_fields_set:
            comment = (request.comment or "").strip() or None
        elif request.opinion == reply.opinion_flag:
            comment = reply.opinion_comment
    if (reply.opinion_flag, reply.opinion_comment) == (request.opinion, comment):
        return False
    reply.opinion_flag = request.opinion
    reply.opinion_comment = comment
    reply.feedback_revision += 1
    reply.updated_by = user_id
    reply.update_time = func.now()
    return True


def source_for(reply) -> dict:
    return {"conversation_id": reply.conversation_id, "assistant_message_id": reply.message_id,
            "reply_revision": reply.reply_revision, "feedback_revision": reply.feedback_revision}


def save_opinion(request: OpinionRequest, user_id: str, tenant_id: str) -> dict | None:
    message, conversation = ConversationMessage, ConversationRecord
    with get_db_session() as session:
        reply = session.scalar(select(message).join(
            conversation, conversation.conversation_id == message.conversation_id,
        ).where(
            message.message_id == request.message_id, message.message_role == "assistant",
            message.delete_flag == "N", message.created_by == user_id,
            conversation.delete_flag == "N", conversation.created_by == user_id,
        ).with_for_update(of=message))
        if reply is None or not tenant_membership_matches(session, user_id, tenant_id):
            raise AppException(ErrorCode.COMMON_RESOURCE_NOT_FOUND, "Reply not found",
                               details={"reason": "reply_not_found"})
        if reply.status != "completed":
            raise AppException(ErrorCode.CHAT_METADATA_VERSION_CONFLICT, "Reply has not completed",
                               details={"reason": "reply_not_completed"})
        changed = change_opinion(reply, request, user_id)
        if changed and reply.source_run_id:
            return source_for(reply)
        return None
