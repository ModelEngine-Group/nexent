# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Read immutable file references within an authorized conversation boundary."""

import json

from sqlalchemy import or_, select

from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.conversation_record import (
    ConversationMessage,
    ConversationRecord,
)
from infrastructure.rdb.conversation_state import tenant_membership_matches


def _items(raw):
    try:
        items = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return []
    return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []


def conversation_files(user_id, tenant_id, conversation_id, pairs, uploads, *, creating=False):
    """Only pair completed messages explicitly present in the server's active history."""
    msg, chat = ConversationMessage, ConversationRecord
    with get_db_session() as session:
        owned = (chat.created_by == user_id, chat.delete_flag == "N")
        if not tenant_membership_matches(session, user_id, tenant_id):
            raise PermissionError("Missing tenant membership")
        if creating:
            if pairs:
                raise PermissionError("Unexpected history on a new conversation")
        elif not session.scalar(select(chat.conversation_id).where(*owned, chat.conversation_id == conversation_id)):
            raise PermissionError("Conversation unavailable")

        # Older upload objects have an owner prefix, but no conversation component.
        if uploads:
            rows = session.scalars(select(msg.minio_files).join(chat, chat.conversation_id == msg.conversation_id)
                                   .where(*owned, chat.conversation_id != conversation_id, msg.delete_flag == "N",
                                          msg.message_role == "user",
                                          or_(*(msg.minio_files.contains(key, autoescape=True) for key in uploads))))
            for raw in rows:
                if any(item.get("object_name") in uploads for item in _items(raw)
                       if isinstance(item.get("object_name"), str)):
                    raise PermissionError("Attachment belongs to another conversation")

        if not pairs:
            return []
        ids = {mid for pair in pairs for mid in pair}
        rows = session.execute(select(msg.message_id, msg.message_role, msg.minio_files).where(
            msg.conversation_id == conversation_id, msg.delete_flag == "N",
            msg.status == "completed", msg.message_id.in_(ids),
        ))
        messages = {row.message_id: row for row in rows}
        files = []
        for question, answer in pairs:
            if question not in messages or answer not in messages:
                continue
            if messages[question].message_role != "user" or messages[answer].message_role != "assistant":
                continue
            for mid in (answer, question):
                files.extend((mid == answer, item) for item in _items(messages[mid].minio_files))
        return files
