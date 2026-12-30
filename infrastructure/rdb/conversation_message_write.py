# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Transactional writes shared by conversation management and Runtime execution."""

import json
from typing import Any, Dict, Optional

from sqlalchemy import desc, func, insert, select, text, update

from contracts.agent.clarification import ClarificationResponse, normalize_form
from contracts.constants.constants import MESSAGE_ROLE
from contracts.conversation.messages import (
    MESSAGE_ANNOTATIONS_UNIT_TYPE,
    MESSAGE_EDIT_ORIGIN_UNIT_TYPE,
    MessageSource,
    normalize_message_annotations,
)
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException, WorkbenchError
from infrastructure.rdb.audit_fields import add_creation_tracking
from infrastructure.rdb.conversation_record import ConversationMessage, ConversationMessageUnit, ConversationRecord
from infrastructure.system_configuration.runtime import get_config_snapshot


def lock_conversation_limit_scope(session, scope: str) -> None:
    """Serialize quota checks for one user or conversation within a transaction."""
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
        {"lock_key": scope},
    )


def enforce_user_conversation_limit(session, user_id: str | None, *, config=None) -> None:
    """Reject creation if the user already owns the configured number of conversations."""
    if not user_id:
        return
    lock_conversation_limit_scope(session, f"conversation-user-limit:{user_id}")
    count = int(session.scalar(select(func.count(ConversationRecord.conversation_id)).where(
        ConversationRecord.created_by == user_id, ConversationRecord.delete_flag == "N",
    )) or 0)
    limit = (config or get_config_snapshot)().get("MAX_CONVERSATIONS_PER_USER")
    if count >= limit:
        raise AppException(
            ErrorCode.TENANT_RESOURCE_EXCEEDED,
            f"You have reached your conversation limit ({limit}). "
            "Delete an existing conversation before creating a new one.",
            details={"resource": "conversations", "scope": "user", "limit": limit, "current_count": count},
        )


def enforce_conversation_turn_limit(
    session,
    conversation_id: int,
    message_role: str,
    user_id: Optional[str],
    message_source: MessageSource = MessageSource.CHAT,
) -> None:
    """Reject a new user message when the conversation turn quota is reached."""
    if not user_id or message_role != MESSAGE_ROLE["USER"] or message_source == MessageSource.AUTOMATION:
        return

    lock_conversation_limit_scope(session, f"conversation-turn-limit:{conversation_id}")
    statement = select(func.count(ConversationMessage.message_id)).where(
        ConversationMessage.conversation_id == conversation_id,
        ConversationMessage.message_role == MESSAGE_ROLE["USER"],
        ConversationMessage.message_source == MessageSource.CHAT.value,
        ConversationMessage.delete_flag == "N",
    )
    turn_count = int(session.scalar(statement) or 0)
    limit = get_config_snapshot().get("MAX_CONVERSATION_TURNS")
    if turn_count >= limit:
        raise AppException(
            ErrorCode.TENANT_RESOURCE_EXCEEDED,
            f"This conversation has reached its turn limit ({limit}). "
            "Start a new conversation to continue.",
            details={
                "resource": "conversation_turns",
                "scope": "conversation",
                "limit": limit,
                "current_count": turn_count,
            },
        )

def touch_conversation_activity(session, conversation_id: int, user_id: Optional[str]) -> None:
    """Advance activity in the same transaction as the visible message write."""
    statement = update(ConversationRecord).where(
        ConversationRecord.conversation_id == conversation_id,
        ConversationRecord.delete_flag == "N",
    )
    if user_id:
        statement = statement.where(ConversationRecord.created_by == user_id)
    session.execute(statement.values(
        last_activity_time=func.greatest(
            ConversationRecord.last_activity_time, func.timezone("UTC", func.clock_timestamp()),
        ),
        update_time=func.clock_timestamp(),
        **({"updated_by": user_id} if user_id else {}),
    ))

def resolve_clarification_response(session, conversation_id, user_id, role, raw):
    """Resolve an owned latest form before writing either side of the response."""

    response = ClarificationResponse.model_validate(raw)
    if role != MESSAGE_ROLE['USER'] or not user_id:
        raise AppException(ErrorCode.COMMON_VALIDATION_ERROR, "Clarification requires an owned user message")
    owned = session.scalar(select(ConversationRecord.conversation_id).where(
        ConversationRecord.conversation_id == conversation_id,
        ConversationRecord.created_by == user_id,
        ConversationRecord.delete_flag == 'N',
    ).with_for_update())
    if owned is None:
        raise AppException(ErrorCode.COMMON_VALIDATION_ERROR, "Clarification conversation is not accessible")
    source = session.execute(select(
        ConversationMessage.message_id, ConversationMessage.message_role, ConversationMessage.status,
    ).where(
        ConversationMessage.conversation_id == conversation_id,
        ConversationMessage.delete_flag == 'N',
    ).order_by(desc(ConversationMessage.message_index), desc(ConversationMessage.message_id)).limit(1)).first()
    if source is None or source.message_role != 'assistant' or source.status != 'completed':
        raise AppException(ErrorCode.COMMON_VALIDATION_ERROR, "Clarification is no longer available")
    units = session.execute(select(
        ConversationMessageUnit.unit_content, ConversationMessageUnit.unit_index, ConversationMessageUnit.unit_type,
    ).where(
        ConversationMessageUnit.conversation_id == conversation_id,
        ConversationMessageUnit.message_id == source.message_id,
        ConversationMessageUnit.unit_type.in_(['human_interaction', 'clarification']),
        ConversationMessageUnit.delete_flag == 'N',
    )).all()
    matches = []
    for unit in units:
        if response.unit_index is not None and unit.unit_index != response.unit_index:
            continue
        try:
            saved = json.loads(unit.unit_content)
            if (isinstance(saved, dict) and type(saved.get('schema_version')) is int
                    and saved['schema_version'] == 1 and saved.get('runtime_mode') == 'native_agent'
                    and saved.get('type') == unit.unit_type == 'human_interaction'
                    and isinstance(saved.get('turn_id'), str) and saved['turn_id'].strip()
                    and isinstance(saved.get('content'), (str, dict))):
                # Only the owned persisted event may carry a single public envelope.
                # Native events allow structured content; client forms stay strict.
                # Nested envelopes are not interpreted.
                content = saved['content']
                saved = json.loads(content) if isinstance(content, str) else content
            if normalize_form(saved) == response.form:
                matches.append(unit)
        except (TypeError, ValueError):
            continue
    if len(matches) != 1:
        raise AppException(ErrorCode.COMMON_VALIDATION_ERROR, "Clarification form does not match the latest question")
    return {**response.model_dump(), 'source_message_id': source.message_id, 'unit_index': matches[0].unit_index}

def assert_workbench_topology(record, config: Dict[str, Any]) -> None:
    """Keep entrypoint and creation workflows stable while allowing chat mounts to change."""
    current = record.workbench_config
    if not isinstance(current, dict) or current.get("schema_version") != 4:
        raise WorkbenchError("WORKBENCH_CONVERSATION_REQUIRED", status_code=409)
    creation_modes = {"skill_create", "agent_create"}
    if current.get("mode") in creation_modes or config.get("mode") in creation_modes:
        if current.get("mode") != config.get("mode"):
            raise WorkbenchError("WORKBENCH_TOPOLOGY_LOCKED")


def insert_conversation_message(
    session, message_data: Dict[str, Any], user_id: Optional[str], status: str = "completed", *,
    message_source: MessageSource = MessageSource.CHAT, execution_identity=None,
    streaming_owner: str | None = None, expected_clarification_source_id: int | None = None,
) -> int:
    """Insert a message and its annotations inside the caller's transaction."""
    message_source = MessageSource(message_source)
    # Ensure conversation_id is integer type
    conversation_id = int(message_data["conversation_id"])
    message_idx = int(message_data["message_idx"])
    message_role = message_data["role"]
    enforce_conversation_turn_limit(
        session=session,
        conversation_id=conversation_id,
        message_role=message_role,
        user_id=user_id,
        message_source=message_source,
    )

    response = None
    if message_data.get('clarification_response') is not None:
        response = resolve_clarification_response(
            session, conversation_id, user_id, message_role, message_data['clarification_response'],
        )
        if (expected_clarification_source_id is not None
                and response["source_message_id"] != expected_clarification_source_id):
            raise AppException(ErrorCode.COMMON_VALIDATION_ERROR, "Clarification source changed")
    origin = message_data.get("edited_from_message_id")
    if origin is not None:
        if message_role != MESSAGE_ROLE["USER"] or not user_id or session.scalar(
            select(ConversationMessage.message_id).where(
                ConversationMessage.conversation_id == conversation_id,
                ConversationMessage.message_id == origin,
                ConversationMessage.message_role == MESSAGE_ROLE["USER"],
                ConversationMessage.message_index < message_idx,
                ConversationMessage.delete_flag == "N",
            )
        ) is None:
            raise AppException(ErrorCode.COMMON_VALIDATION_ERROR, "Invalid edit source")
    annotations = None
    if message_data.get('annotations') is not None:
        annotations = normalize_message_annotations(message_data['annotations'])

    minio_files = message_data.get('minio_files')
    # Convert minio_files to JSON string for storage
    if minio_files is not None:
        # If minio_files is already a string, use it directly; otherwise convert to JSON string
        if not isinstance(minio_files, str):
            minio_files = json.dumps(minio_files)

    # Prepare data dictionary
    data = {"conversation_id": conversation_id, "message_index": message_idx, "message_role": message_role,
            "message_content": message_data['content'], "minio_files": minio_files, "opinion_flag": None,
            "delete_flag": 'N', "status": status, "message_source": message_source.value}
    if streaming_owner is not None:
        data["streaming_owner"] = streaming_owner
    if user_id:
        data = add_creation_tracking(data, user_id)

    # insert into conversation_message_t
    stmt = insert(ConversationMessage).values(**data).returning(ConversationMessage.message_id)
    result = session.execute(stmt)
    message_id = result.scalar()
    if execution_identity is not None:
        from infrastructure.rdb.agent_execution import bind_assistant_message

        bind_assistant_message(session, execution_identity, message_id)
    if response is not None:
        unit_data = {
            'conversation_id': conversation_id, 'message_id': message_id,
            'unit_index': 0, 'unit_type': 'clarification_response',
            'unit_content': json.dumps(response, ensure_ascii=False),
            'unit_status': 'completed', 'delete_flag': 'N',
        }
        if user_id:
            unit_data = add_creation_tracking(unit_data, user_id)
        session.execute(insert(ConversationMessageUnit).values(**unit_data))
    if origin is not None:
        edit_unit = add_creation_tracking({
            "conversation_id": conversation_id, "message_id": message_id,
            "unit_index": 0, "unit_type": MESSAGE_EDIT_ORIGIN_UNIT_TYPE,
            "unit_content": json.dumps(origin), "unit_status": "completed", "delete_flag": "N",
        }, user_id)
        session.execute(insert(ConversationMessageUnit).values(**edit_unit))
    if annotations is not None and message_role == MESSAGE_ROLE["USER"]:
        # Reply annotations ride as a structured unit so the stored
        # message_content stays clean; the unit drives history rendering
        # and the model-facing merge for later turns.
        annotation_unit = {
            'conversation_id': conversation_id, 'message_id': message_id,
            'unit_index': 0, 'unit_type': MESSAGE_ANNOTATIONS_UNIT_TYPE,
            'unit_content': json.dumps(
                [item.model_dump(mode="json") for item in annotations],
                ensure_ascii=False,
            ),
            'unit_status': 'completed', 'delete_flag': 'N',
        }
        if user_id:
            annotation_unit = add_creation_tracking(annotation_unit, user_id)
        session.execute(insert(ConversationMessageUnit).values(**annotation_unit))
    if message_role == MESSAGE_ROLE["USER"] or (
        message_role == MESSAGE_ROLE["ASSISTANT"] and message_data["content"] and status != "streaming"
    ):
        touch_conversation_activity(session, conversation_id, user_id)
    return message_id
