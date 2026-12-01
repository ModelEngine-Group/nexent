# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import json
import logging
import re
from contextlib import nullcontext
from copy import deepcopy
from typing import Any, Dict, List, Optional, Sequence, Set

from sqlalchemy import and_, asc, case, desc, func, insert, or_, select, text, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from infrastructure.system_configuration.runtime import get_config_snapshot
from contracts.clarification import ClarificationResponse, normalize_form
from contracts.constants.constants import (
    ASSET_OWNER_ROLE,
    ASSET_OWNER_TENANT_ID,
    CHAT_MODE_VALUES,
    DEFAULT_TENANT_ID,
    HISTORY_SUMMARY_UNIT_TYPE,
    MESSAGE_ROLE,
)
from contracts.conversation import (
    ConversationHistory,
    MESSAGE_ANNOTATIONS_UNIT_TYPE,
    MessageSource,
    decode_activity_cursor,
    encode_activity_cursor,
    format_annotations_for_llm,
    normalize_message_annotations,
    parse_message_annotation_unit,
)
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException, ConversationNotFoundError, RuntimeMetadataVersionConflict, WorkbenchConfigVersionConflict, WorkbenchError
from contracts.agentos import RUN_ID_PATTERN
from contracts.runtime_metadata import strip_reserved_runtime_metadata_fields
from contracts.conversation import MessageSource, decode_activity_cursor, encode_activity_cursor

from infrastructure.rdb.orm import as_dict
from contracts.errors.exceptions import (
    AppException,
    ConversationNotFoundError,
    HistorySummaryPersistenceError,
    RuntimeMetadataVersionConflict,
    WorkbenchConfigVersionConflict,
    WorkbenchError,
)
from contracts.roles import has_any_role, roles_from_record
from infrastructure.rdb.client import db_client, get_db_session
from management.db.conversation.branch_titles import build_branch_title as _build_branch_title
from management.db.conversation.classification import (
    executor_system_key,
    is_workbench_history,
)
from management.db.identity.user_tenant import get_user_tenant_by_user_id
from management.db.automation.models import AgentAutomationProposal
from management.db.conversation.models import (
    ConversationMessage,
    ConversationMessageUnit,
    ConversationRecord,
    ConversationSourceImage,
    ConversationSourceSearch,
)
from management.db.knowledge_base.models import KnowledgeRecord
from management.utils.audit_fields import add_creation_tracking, add_update_tracking
from infrastructure.rdb.orm import as_dict


def load_execution_result_content(
    user_id: str, tenant_id: str, conversation_id: int, message_id: int, unit_index: int,
) -> str:
    """Load one execution unit in the caller's current conversation scope."""

    from infrastructure.rdb.conversation_state import load_execution_result_record

    record = load_execution_result_record(user_id, tenant_id, conversation_id, message_id, unit_index)
    if record["record_type"] != "execution_result":
        raise PermissionError("Execution result is unavailable or not authorized")
    payload = json.loads(record["content"])
    if not isinstance(payload, dict) or not isinstance(payload.get("content"), str):
        raise ValueError("Invalid persisted execution content")
    return payload["content"]

logger = logging.getLogger(__name__)


def _serialize_unit_content(content: Any) -> str:
    """Serialize structured unit content for the text database column."""
    if isinstance(content, str):
        return content
    return json.dumps(content, ensure_ascii=False)


def _compact_native_thinking_units(units):
    """Coalesce Jiuwen text by step and block, retaining the first unit index."""
    compacted = []
    groups = {}
    for unit in units:
        kind = unit.get("unit_type")
        if kind not in {"model_output", "model_output_deep_thinking"}:
            compacted.append(unit)
            continue
        payload = unit.get("unit_content")
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except ValueError:
                compacted.append(unit)
                continue
        if (not isinstance(payload, dict) or payload.get("type") != kind
                or payload.get("schema_version") != 1 or payload.get("runtime_mode") != "native_agent"
                or payload.get("agent_core") != "jiuwen" or not isinstance(payload.get("content"), str)):
            compacted.append(unit)
            continue

        turn_id, step_id, block_id = (payload.get(field) for field in ("turn_id", "step_id", "block_id"))
        key = (kind, turn_id, step_id, block_id, unit.get("invocation_id"), payload.get("attempt_id"))
        if not turn_id or not (step_id or block_id) or any(value is not None and not isinstance(value, str) for value in key):
            compacted.append(unit)
            continue
        if key not in groups:
            stored_kind = "model_output_thinking" if kind == "model_output" else kind
            envelope = {**payload, "type": stored_kind}
            groups[key] = (envelope, [])
            compacted.append({**unit, "unit_type": stored_kind, "unit_content": envelope})
        groups[key][1].append(payload["content"])

    for envelope, fragments in groups.values():
        envelope["content"] = "".join(fragments)
    return compacted


def _optional_conversation_column(name: str, fallback: Any):
    """Keep rolling-schema and unit-test stubs readable during migration."""
    column = getattr(ConversationRecord, name, None)
    return column if column is not None else fallback


def _parse_history_summary_content(content: Any) -> Optional[Dict[str, Any]]:
    """Return a valid summary payload, or ``None`` for malformed/stale units."""
    try:
        payload = json.loads(content) if isinstance(content, str) else content
        if not isinstance(payload, dict) or not isinstance(payload.get("summary"), dict):
            return None
        boundary = payload.get("covered_through_message_id")
        if isinstance(boundary, bool) or int(boundary) <= 0:
            return None
        payload["covered_through_message_id"] = int(boundary)
        return payload
    except (TypeError, ValueError, json.JSONDecodeError):
        return None


def _get_user_tenant(user_id: str) -> Optional[Dict[str, Any]]:
    """Resolve tenant ownership lazily to keep database modules decoupled."""

    return get_user_tenant_by_user_id(user_id)


def _get_effective_tenant_id(user_tenant: Dict[str, Any]) -> str:
    """Resolve legacy empty tenant fields consistently with authentication."""

    tenant_id = user_tenant.get("tenant_id")
    if tenant_id:
        return tenant_id
    if has_any_role(roles_from_record(user_tenant), {ASSET_OWNER_ROLE}):
        return ASSET_OWNER_TENANT_ID
    return DEFAULT_TENANT_ID


def _lock_conversation_limit_scope(session, scope: str) -> None:
    """Serialize quota checks for one user or conversation within a transaction."""
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
        {"lock_key": scope},
    )


def _enforce_user_conversation_limit(session, user_id: Optional[str]) -> None:
    """Reject creation when a user already owns the configured number of conversations."""
    if not user_id:
        return

    _lock_conversation_limit_scope(session, f"conversation-user-limit:{user_id}")
    statement = select(func.count(ConversationRecord.conversation_id)).where(
        ConversationRecord.created_by == user_id,
        ConversationRecord.delete_flag == "N",
    )
    conversation_count = int(session.scalar(statement) or 0)
    limit = get_config_snapshot().get("MAX_CONVERSATIONS_PER_USER")
    if conversation_count >= limit:
        raise AppException(
            ErrorCode.TENANT_RESOURCE_EXCEEDED,
            f"Conversation history limit reached: maximum {limit} conversations per user",
            details={
                "resource": "conversations",
                "scope": "user",
                "limit": limit,
                "current_count": conversation_count,
            },
        )


def _enforce_conversation_turn_limit(
    session,
    conversation_id: int,
    message_role: str,
    user_id: Optional[str],
    message_source: MessageSource = MessageSource.CHAT,
) -> None:
    """Reject a new user message when the conversation turn quota is reached."""
    if not user_id or message_role != MESSAGE_ROLE["USER"] or message_source == MessageSource.AUTOMATION:
        return

    _lock_conversation_limit_scope(session, f"conversation-turn-limit:{conversation_id}")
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
            f"Conversation turn limit reached: maximum {limit} turns per conversation",
            details={
                "resource": "conversation_turns",
                "scope": "conversation",
                "limit": limit,
                "current_count": turn_count,
            },
        )


def create_conversation(
    conversation_title: str,
    user_id: Optional[str] = None,
    agent_id: Optional[int] = None,
    chat_mode: Optional[str] = None,
    knowledge_scope: Optional[Dict[str, Any]] = None,
    runtime_metadata: Optional[Dict[str, Any]] = None,
    workbench_config: Optional[Dict[str, Any]] = None,
    *,
    reserved_conversation_id: int | None = None,
    db_session=None,
    target: Optional[Dict[str, Any]] = None,
    model_parameter_preferences: Optional[Dict[str, Any]] = None,
    selected_model_id: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Create a new conversation record

    Args:
        conversation_title: Conversation title
        user_id: Reserved parameter for created_by and updated_by fields
        agent_id: Agent used by the latest run in this conversation
        chat_mode: Initial UI chat mode ('planning' or 'execution'). Defaults
            to the column default ('execution') when omitted.

    Returns:
        Dict[str, Any]: Dictionary containing complete information of the newly created conversation
    """
    with (get_db_session() if db_session is None else get_db_session(db_session)) as session:
        _enforce_user_conversation_limit(session, user_id)
        if user_id and agent_id and target and target.get("type") in ("agent", "skill"):
            _lock_conversation_limit_scope(session, f"creator-history:{user_id}:{agent_id}:{target['type']}:{target['id']}")

        # Prepare data dictionary
        data = {"conversation_title": conversation_title, "delete_flag": "N"}
        if reserved_conversation_id is not None:
            data["conversation_id"] = reserved_conversation_id
        if target is not None:
            data["target"] = deepcopy(target)
            if target.get("type") in ("agent", "skill"):
                data["last_activity_time"] = func.timezone("UTC", func.clock_timestamp())
        if agent_id is not None:
            data["agent_id"] = agent_id
        if chat_mode is not None:
            data["chat_mode"] = chat_mode
        if knowledge_scope is not None:
            data["knowledge_scope"] = knowledge_scope
        if runtime_metadata is not None:
            data["runtime_metadata"] = deepcopy(strip_reserved_runtime_metadata_fields(runtime_metadata))
            data["runtime_metadata_version"] = 1
        if workbench_config is not None:
            data["workbench_config"] = deepcopy(workbench_config)
            data["workbench_config_version"] = 1
        if selected_model_id is not None:
            data["selected_model_id"] = selected_model_id
        if model_parameter_preferences:
            data["model_parameter_preferences"] = deepcopy(model_parameter_preferences)
        if user_id:
            data = add_creation_tracking(data, user_id)

        stmt = (
            insert(ConversationRecord)
            .values(**data)
            .returning(
                ConversationRecord.conversation_id,
                ConversationRecord.conversation_title,
                ConversationRecord.agent_id,
                _optional_conversation_column("target", None),
                ConversationRecord.chat_mode,
                ConversationRecord.knowledge_scope,
                ConversationRecord.runtime_metadata,
                ConversationRecord.runtime_metadata_version,
                _optional_conversation_column("workbench_config", None),
                _optional_conversation_column("workbench_config_version", 0),
                (func.extract("epoch", ConversationRecord.create_time) * 1000).label("create_time"),
                (func.extract("epoch", ConversationRecord.update_time) * 1000).label("update_time"),
            )
        )

        record = session.execute(stmt).fetchone()
        from infrastructure.rdb.trajectory.repository import seed_conversation
        seed_conversation(session, record.conversation_id, user_id, agent_id)
        retain_creator_histories(user_id, agent_id, target, session=session)

        # Convert to dictionary and ensure timestamps are integers
        result_dict = {
            "conversation_id": record.conversation_id,
            "conversation_title": record.conversation_title,
            "agent_id": record.agent_id,
            "target": record.target if isinstance(getattr(record, "target", None), dict) else None,
            "chat_mode": record.chat_mode or "execution",
            "knowledge_scope": record.knowledge_scope,
            "runtime_metadata": strip_reserved_runtime_metadata_fields(record.runtime_metadata),
            "runtime_metadata_version": record.runtime_metadata_version or 0,
            "workbench_config": (
                record.workbench_config if isinstance(getattr(record, "workbench_config", None), dict) else None
            ),
            "workbench_config_version": (
                record.workbench_config_version
                if isinstance(getattr(record, "workbench_config_version", None), int)
                else 0
            ),
            "create_time": int(record.create_time),
            "update_time": int(record.update_time),
        }
        return result_dict


def _activity_time_expression():
    """Use naive UTC creation for empty or pre-backfill conversations."""
    return func.coalesce(
        ConversationRecord.last_activity_time,
        ConversationRecord.create_time,
    )


def _touch_conversation_activity(session, conversation_id: int, user_id: Optional[str]) -> None:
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


def create_conversation_message(message_data: Dict[str, Any], user_id: Optional[str] = None,
                                 status: str = 'completed', *, _session=None,
                                 message_source: MessageSource = MessageSource.CHAT, execution_identity=None,
                                 streaming_owner: str | None = None, db_session=None,
                                 expected_clarification_source_id: int | None = None) -> int:
    """
    Create a conversation message record

    Args:
        message_data: Dictionary containing message data, must include the following fields:
            - conversation_id: Conversation ID (integer)
            - message_idx: Message index (integer)
            - role: Message role
            - content: Message content
            - minio_files: JSON string of attachment information
        user_id: Reserved parameter for created_by and updated_by fields
        status: Lifecycle status (pending / streaming / completed / failed / stopped)

    Returns:
        int: Newly created message ID (auto-increment ID)
    """
    message_source = MessageSource(message_source)
    with (nullcontext(_session) if _session is not None else
          get_db_session() if db_session is None else get_db_session(db_session)) as session:
        # Ensure conversation_id is integer type
        conversation_id = int(message_data["conversation_id"])
        message_idx = int(message_data["message_idx"])
        message_role = message_data["role"]
        _enforce_conversation_turn_limit(
            session=session,
            conversation_id=conversation_id,
            message_role=message_role,
            user_id=user_id,
            message_source=message_source,
        )

        response = None
        if message_data.get('clarification_response') is not None:
            response = _resolve_clarification_response(
                session, conversation_id, user_id, message_role, message_data['clarification_response'],
            )
            if (expected_clarification_source_id is not None
                    and response["source_message_id"] != expected_clarification_source_id):
                raise AppException(ErrorCode.COMMON_VALIDATION_ERROR, "Clarification source changed")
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
            _touch_conversation_activity(session, conversation_id, user_id)
        return message_id


def append_conversation_user_message(
    conversation_id: int, content: str, minio_files, user_id: str, *,
    message_source: MessageSource = MessageSource.CHAT,
    clarification_response=None,
    annotations=None,
) -> tuple[int, int]:
    """Reserve an ordered user/assistant pair independently of client history."""
    with get_db_session() as session:
        _lock_conversation_limit_scope(session, f"conversation-turn-limit:{conversation_id}")
        allowed = session.scalar(select(ConversationRecord.conversation_id).where(
            ConversationRecord.conversation_id == conversation_id,
            ConversationRecord.created_by == user_id,
            ConversationRecord.delete_flag == "N",
        ))
        if allowed is None:
            raise ConversationNotFoundError("Conversation not found")
        latest = session.scalar(select(func.max(ConversationMessage.message_index)).where(
            ConversationMessage.conversation_id == conversation_id,
            ConversationMessage.delete_flag == "N",
        ))
        index = 0 if latest is None else max(0, (int(latest) // 2 + 1) * 2)
        message_id = create_conversation_message({
            "conversation_id": conversation_id, "message_idx": index, "role": MESSAGE_ROLE["USER"],
            "content": content, "minio_files": minio_files,
            **({"annotations": annotations} if annotations is not None else {}),
            **({"clarification_response": clarification_response} if clarification_response is not None else {}),
        }, user_id, _session=session, **(
            {"message_source": MessageSource(message_source)} if MessageSource(message_source) != MessageSource.CHAT else {}
        ))
        return message_id, index


def resolve_conversation_retry_user(
    conversation_id: int, user_id: str, message_id: int, message_index: Optional[int],
    content: str, minio_files,
) -> tuple[int, int]:
    """Authorize a retry boundary without appending another user turn."""
    def file_keys(value):
        if isinstance(value, str):
            value = json.loads(value)
        return [item.get("object_name") or item.get("url") or item.get("name")
                if isinstance(item, dict) else item for item in (value or [])]

    with get_db_session() as session:
        _lock_conversation_limit_scope(session, f"conversation-turn-limit:{conversation_id}")
        owned = session.scalar(select(ConversationRecord.conversation_id).where(
            ConversationRecord.conversation_id == conversation_id,
            ConversationRecord.created_by == user_id, ConversationRecord.delete_flag == "N",
        ))
        if owned is None:
            raise ConversationNotFoundError("Conversation not found")
        target = session.scalar(select(ConversationMessage).where(
            ConversationMessage.conversation_id == conversation_id,
            ConversationMessage.message_id == message_id,
            ConversationMessage.created_by == user_id,
            ConversationMessage.message_role == "user", ConversationMessage.delete_flag == "N",
        ))
        if (target is None or target.message_index is None or target.message_index < 0
                or (message_index is not None and target.message_index != message_index)
                or target.message_content != content or file_keys(target.minio_files) != file_keys(minio_files)):
            raise AppException(ErrorCode.COMMON_VALIDATION_ERROR, "Invalid retry target")
        answer = session.scalar(select(ConversationMessage.message_id).where(
            ConversationMessage.conversation_id == conversation_id,
            ConversationMessage.message_index == target.message_index + 1,
            ConversationMessage.message_role == "assistant", ConversationMessage.delete_flag == "N",
        ).limit(1))
        if answer is None:
            raise AppException(ErrorCode.COMMON_VALIDATION_ERROR, "Retry target has no answer")
        return target.message_id, target.message_index


def _resolve_clarification_response(session, conversation_id, user_id, role, raw):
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
                    and isinstance(saved.get('content'), str)):
                # Only the owned persisted event may carry a single public envelope.
                # Client forms remain strict data; nested envelopes are not interpreted.
                saved = json.loads(saved['content'])
            if normalize_form(saved) == response.form:
                matches.append(unit)
        except (TypeError, ValueError):
            continue
    if len(matches) != 1:
        raise AppException(ErrorCode.COMMON_VALIDATION_ERROR, "Clarification form does not match the latest question")
    return {**response.model_dump(), 'source_message_id': source.message_id, 'unit_index': matches[0].unit_index}


def create_message_units(message_units: List[Dict[str, Any]], message_id: int, conversation_id: int,
                         user_id: Optional[str] = None) -> List[int]:
    """
    Batch create message unit records

    Args:
        message_units: List of message units, each containing:
            - type: Unit type
            - content: Unit content
            - tool_call_id (optional): ID of the originating tool invocation
        message_id: Message ID (integer)
        conversation_id: Conversation ID (integer)
        user_id: Reserved parameter for created_by and updated_by fields

    Returns:
        List[int]: List of newly created unit IDs
    """
    if not message_units:
        return []  # No message units, return empty list

    with get_db_session() as session:
        # Ensure IDs are integer type
        message_id = int(message_id)
        conversation_id = int(conversation_id)

        # Create units one by one to get unit_ids
        unit_ids = []
        for idx, unit in enumerate(message_units):
            # Basic data
            row_data = {
                "message_id": message_id,
                "conversation_id": conversation_id,
                "unit_index": idx,
                "unit_type": unit["type"],
                "unit_content": _serialize_unit_content(unit["content"]),
                "tool_call_id": unit.get("tool_call_id"),
                "invocation_id": unit.get("invocation_id"),
                "delete_flag": "N",
            }

            if user_id:
                row_data["created_by"] = user_id
                row_data["updated_by"] = user_id

            # Insert and get unit_id
            stmt = insert(ConversationMessageUnit).values(**row_data).returning(ConversationMessageUnit.unit_id)
            result = session.execute(stmt)
            unit_id = result.scalar_one()
            unit_ids.append(unit_id)

        return unit_ids


def _lock_projection_conversation(session, conversation_id: int, user_id: str) -> None:
    conversation = session.scalar(
        select(ConversationRecord.conversation_id).where(
            ConversationRecord.conversation_id == conversation_id,
            ConversationRecord.created_by == user_id,
            ConversationRecord.delete_flag == "N",
        ).with_for_update()
    )
    if conversation is None:
        raise ValueError("Conversation does not exist or is not accessible")


def get_prepared_projection_receipt(
    *, projection_run_id: str, conversation_id: int, message_index: int,
    message_source: MessageSource, user_id: str, tenant_id: str,
) -> tuple[int, str] | None:
    from infrastructure.rdb.conversation_state import tenant_membership_matches
    from management.db.conversation.projection_receipt import ConversationProjectionReceipt

    receipt = ConversationProjectionReceipt
    with get_db_session() as session:
        if not tenant_membership_matches(session, user_id, tenant_id):
            return None
        row = session.execute(
            select(receipt.message_id, ConversationMessage.status)
            .join(ConversationMessage, ConversationMessage.message_id == receipt.message_id)
            .join(ConversationRecord, ConversationRecord.conversation_id == ConversationMessage.conversation_id)
            .where(
                receipt.run_id == projection_run_id, receipt.tenant_id == tenant_id,
                receipt.created_by == user_id, receipt.delete_flag == "N",
                ConversationMessage.conversation_id == conversation_id, ConversationMessage.created_by == user_id,
                ConversationMessage.message_role == "assistant", ConversationMessage.delete_flag == "N",
                ConversationMessage.message_index == message_index,
                ConversationMessage.message_source == MessageSource(message_source).value,
                ConversationRecord.created_by == user_id, ConversationRecord.delete_flag == "N",
            )
        ).one_or_none()
        return (row.message_id, row.status) if row is not None else None


def persist_prepared_assistant_projection(
    *, projection_run_id: str, conversation_id: int, message_index: int, message_source: MessageSource,
    user_id: str, tenant_id: str, assistant_message_id: int | None = None, memory_agent_id: int | None = None,
    memory_source_message_id: int | None = None, **batch,
) -> int:
    """Create or replay a remote projection in the same transaction as its receipt."""
    from infrastructure.rdb.conversation_state import tenant_membership_matches
    from management.db.conversation.projection_receipt import ConversationProjectionReceipt

    if not isinstance(projection_run_id, str) or not re.fullmatch(RUN_ID_PATTERN, projection_run_id):
        raise ValueError("Invalid assistant projection run ID")
    with get_db_session() as session:
        if not tenant_membership_matches(session, user_id, tenant_id):
            raise ValueError("Conversation does not exist or is not accessible")
        _lock_projection_conversation(session, conversation_id, user_id)
        receipt = ConversationProjectionReceipt
        existing = session.execute(
            select(receipt.message_id, receipt.created_by, receipt.tenant_id, ConversationMessage.conversation_id,
                   ConversationMessage.message_index, ConversationMessage.message_source)
            .join(ConversationMessage, ConversationMessage.message_id == receipt.message_id)
            .where(receipt.run_id == projection_run_id, receipt.delete_flag == "N")
        ).first()
        source = MessageSource(message_source).value
        if existing is not None:
            if (existing.created_by, existing.tenant_id, existing.conversation_id) != (user_id, tenant_id, conversation_id):
                raise ValueError("Conversation does not exist or is not accessible")
            if (existing.message_index, existing.message_source) != (message_index, source):
                raise ValueError("Assistant projection conflicts with the original message index or source")
            message_id = existing.message_id
            if assistant_message_id is not None and assistant_message_id != message_id:
                raise ValueError("Assistant projection does not match the reserved message")
        elif assistant_message_id is not None:
            message_id = session.scalar(select(ConversationMessage.message_id).where(
                ConversationMessage.message_id == assistant_message_id,
                ConversationMessage.conversation_id == conversation_id,
                ConversationMessage.created_by == user_id, ConversationMessage.delete_flag == "N",
                ConversationMessage.message_role == "assistant", ConversationMessage.message_source == source,
                ConversationMessage.message_index == message_index, ConversationMessage.streaming_owner == "management",
            ))
            if message_id is None:
                raise ValueError("Assistant projection does not match the reserved message")
        else:
            message_id = session.scalar(insert(ConversationMessage).values(
                conversation_id=conversation_id, message_index=message_index, message_role="assistant",
                message_source=source, message_content="", status="streaming",
                created_by=user_id, updated_by=user_id, delete_flag="N",
            ).returning(ConversationMessage.message_id))
        persist_assistant_run_batch(
            message_id, conversation_id, user_id=user_id, tenant_id=tenant_id,
            projection_run_id=projection_run_id, db_session=session, **batch,
        )
        if memory_agent_id is not None:
            from management.db.conversation.memory_completion import enqueue, read_omitted_memory_query

            if (source == MessageSource.AUTOMATION.value and memory_source_message_id is None
                    and read_omitted_memory_query(session, projection_run_id, conversation_id, message_id,
                                                 user_id, tenant_id, memory_agent_id, source) is None):
                raise ValueError("Automation Memory completion requires its original prompt message")
            enqueue(session, projection_run_id, memory_agent_id, user_id,
                    batch["terminal_status"], batch["message_content"] or "", source_message_id=memory_source_message_id)
        return message_id
def _select_branch_turn_rows(
    rows: Sequence[ConversationMessage],
    turn_index: int,
    source_message_id: Optional[int] = None,
    answer_index: Optional[int] = None,
) -> List[ConversationMessage]:
    """Select one answer per turn, ending at the explicitly selected version.

    Keep regenerated assistant rows until version selection. Collapsing them
    by message_index first would lose older answers still visible in the UI.
    Runtime answer ordinals follow the same message_index/message_id ordering
    as history loading; a persisted ID takes precedence when available.
    """
    latest_users = {
        int(row.message_index): row
        for row in rows
        if row.message_role == MESSAGE_ROLE["USER"]
    }
    turns: List[List[ConversationMessage]] = []
    preamble: List[ConversationMessage] = []
    for row in rows:
        if row.message_role == MESSAGE_ROLE["USER"]:
            if row is not latest_users[int(row.message_index)]:
                continue
            turns.append([row])
        elif turns:
            turns[-1].append(row)
        else:
            preamble.append(row)
    if turn_index < 1 or turn_index > len(turns):
        raise ValueError(f"turn_index {turn_index} exceeds the {len(turns)} turns in the conversation")

    branch_rows = list(preamble)
    for index, turn in enumerate(turns[:turn_index], start=1):
        answers = [row for row in turn if row.message_role == MESSAGE_ROLE["ASSISTANT"]]
        selected = answers[-1] if answers else None
        if index == turn_index:
            if source_message_id is not None:
                selected = next(
                    (row for row in answers if int(row.message_id) == source_message_id), None
                )
                if selected is None:
                    raise ValueError("source_message_id does not identify an answer in the selected turn")
            elif answer_index is not None:
                if not 1 <= answer_index <= len(answers):
                    raise ValueError("answer_index does not identify an answer in the selected turn")
                selected = answers[answer_index - 1]
        for row in turn:
            if row.message_role != MESSAGE_ROLE["ASSISTANT"] or row is selected:
                branch_rows.append(row)
            if row is selected:
                break
    return branch_rows


def branch_conversation(
    conversation_id: int,
    turn_index: int,
    user_id: Optional[str] = None,
    source_message_id: Optional[int] = None,
    answer_index: Optional[int] = None,
) -> Optional[Dict[str, Any]]:
    """
    Branch a conversation into a new one up to and including the given turn.

    Copies conversation-level configuration plus the active messages, units and
    search/image sources of every turn up to and including ``turn_index``
    (1-based over active user rows). MinIO file references inside
    ``minio_files`` are shared, not copied; the original conversation and its
    rows stay untouched.

    Args:
        conversation_id: Source conversation ID (integer)
        turn_index: 1-based Q&A turn (inclusive) marking the branch point
        user_id: User that must own the source conversation
        source_message_id: Exact persisted answer to retain in the final turn
        answer_index: 1-based answer version for messages with runtime-only IDs

    Returns:
        Optional[Dict[str, Any]]: New conversation data, or None when the
        source conversation does not exist or is not accessible
    """
    conversation_id = int(conversation_id)
    turn_index = int(turn_index)
    if turn_index < 1:
        raise ValueError("turn_index must be a 1-based turn number")

    with get_db_session() as session:
        # Take the user-quota advisory lock before any row lock so the lock
        # ordering matches create_conversation (advisory -> row).
        _enforce_user_conversation_limit(session, user_id)

        conversation = session.scalars(
            select(ConversationRecord)
            .where(
                ConversationRecord.conversation_id == conversation_id,
                ConversationRecord.delete_flag == "N",
                *([ConversationRecord.created_by == user_id] if user_id else []),
            )
            .with_for_update()
        ).first()
        if conversation is None:
            return None

        message_rows = session.scalars(
            select(ConversationMessage)
            .where(
                ConversationMessage.conversation_id == conversation_id,
                ConversationMessage.delete_flag == "N",
            )
            .order_by(asc(ConversationMessage.message_index), asc(ConversationMessage.message_id))
            .with_for_update()
        ).all()

        branch_rows = _select_branch_turn_rows(
            message_rows, turn_index, source_message_id=source_message_id, answer_index=answer_index
        )

        # The existing user advisory lock serializes numbering for branches
        # created by the same owner. Other users and deleted rows do not count.
        existing_titles = session.scalars(
            select(ConversationRecord.conversation_title).where(
                ConversationRecord.created_by == (user_id or conversation.created_by),
                ConversationRecord.delete_flag == "N",
            )
        ).all()
        conversation_data = {
            "conversation_title": _build_branch_title(
                conversation.conversation_title, existing_titles
            ),
            "delete_flag": "N",
            "agent_id": conversation.agent_id,
            "chat_mode": conversation.chat_mode,
            "runtime_metadata": deepcopy(strip_reserved_runtime_metadata_fields(conversation.runtime_metadata)),
            "runtime_metadata_version": 1,
        }
        # SQLAlchemy serializes Python None bound to a JSONB column as the JSON
        # value null (not SQL NULL), and agent-chat history filters on
        # "workbench_config IS NULL": binding an absent declaration would hide
        # the branched conversation from every agent-chat list. Copy nullable
        # JSONB values only when the source actually declares them, mirroring
        # create_conversation.
        if conversation.knowledge_scope is not None:
            conversation_data["knowledge_scope"] = deepcopy(
                conversation.knowledge_scope
            )
        if conversation.workbench_config is not None:
            conversation_data["workbench_config"] = deepcopy(
                conversation.workbench_config
            )
            conversation_data["workbench_config_version"] = 1
        if user_id:
            conversation_data = add_creation_tracking(conversation_data, user_id)

        new_conversation = session.execute(
            insert(ConversationRecord)
            .values(**conversation_data)
            .returning(
                ConversationRecord.conversation_id,
                ConversationRecord.conversation_title,
                ConversationRecord.agent_id,
                ConversationRecord.chat_mode,
                ConversationRecord.knowledge_scope,
                ConversationRecord.runtime_metadata,
                ConversationRecord.runtime_metadata_version,
                _optional_conversation_column("workbench_config", None),
                _optional_conversation_column("workbench_config_version", 0),
                (func.extract("epoch", ConversationRecord.create_time) * 1000).label("create_time"),
                (func.extract("epoch", ConversationRecord.update_time) * 1000).label("update_time"),
            )
        ).fetchone()

        new_conversation_id = int(new_conversation.conversation_id)
        branch_message_ids = [int(row.message_id) for row in branch_rows]

        units_by_message: Dict[int, List[ConversationMessageUnit]] = {}
        searches_by_message: Dict[int, List[ConversationSourceSearch]] = {}
        images_by_message: Dict[int, List[ConversationSourceImage]] = {}
        if branch_message_ids:
            for unit in session.scalars(
                select(ConversationMessageUnit)
                .where(
                    ConversationMessageUnit.message_id.in_(branch_message_ids),
                    ConversationMessageUnit.delete_flag == "N",
                )
                .order_by(asc(ConversationMessageUnit.message_id), asc(ConversationMessageUnit.unit_index))
            ).all():
                units_by_message.setdefault(int(unit.message_id), []).append(unit)

            for search in session.scalars(
                select(ConversationSourceSearch).where(
                    ConversationSourceSearch.message_id.in_(branch_message_ids),
                    ConversationSourceSearch.delete_flag == "N",
                )
            ).all():
                searches_by_message.setdefault(int(search.message_id), []).append(search)

            for image in session.scalars(
                select(ConversationSourceImage).where(
                    ConversationSourceImage.message_id.in_(branch_message_ids),
                    ConversationSourceImage.delete_flag == "N",
                )
            ).all():
                images_by_message.setdefault(int(image.message_id), []).append(image)

        copied_unit_ids = {
            int(unit.unit_id)
            for units in units_by_message.values()
            for unit in units
        }

        message_id_map: Dict[int, int] = {}
        for row in branch_rows:
            # opinion_flag is intentionally not copied: user feedback stays
            # attached to the original conversation's messages.
            message_data = {
                "conversation_id": new_conversation_id,
                "message_index": row.message_index,
                "message_role": row.message_role,
                "message_source": row.message_source or MessageSource.CHAT.value,
                "message_content": row.message_content,
                "minio_files": row.minio_files,
                "status": row.status or "completed",
                "delete_flag": "N",
            }
            if user_id:
                message_data = add_creation_tracking(message_data, user_id)
            message_id_map[int(row.message_id)] = int(
                session.execute(
                    insert(ConversationMessage)
                    .values(**message_data)
                    .returning(ConversationMessage.message_id)
                ).scalar_one()
            )

        unit_id_map: Dict[int, int] = {}
        for old_message_id, units in units_by_message.items():
            for unit in units:
                unit_data = {
                    "message_id": message_id_map[old_message_id],
                    "conversation_id": new_conversation_id,
                    "unit_index": unit.unit_index,
                    "unit_type": unit.unit_type,
                    "unit_content": unit.unit_content,
                    "unit_status": unit.unit_status or "completed",
                    "tool_call_id": unit.tool_call_id,
                    "invocation_id": unit.invocation_id,
                    "delete_flag": "N",
                }
                if user_id:
                    unit_data = add_creation_tracking(unit_data, user_id)
                unit_id_map[int(unit.unit_id)] = int(
                    session.execute(
                        insert(ConversationMessageUnit)
                        .values(**unit_data)
                        .returning(ConversationMessageUnit.unit_id)
                    ).scalar_one()
                )

        for old_message_id, searches in searches_by_message.items():
            for search in searches:
                search_data = {
                    "message_id": message_id_map[old_message_id],
                    "conversation_id": new_conversation_id,
                    "unit_id": (
                        unit_id_map.get(int(search.unit_id))
                        if search.unit_id is not None and int(search.unit_id) in copied_unit_ids
                        else None
                    ),
                    "source_type": search.source_type,
                    "source_title": search.source_title,
                    "source_location": search.source_location,
                    "source_content": search.source_content,
                    "score_overall": search.score_overall,
                    "score_accuracy": search.score_accuracy,
                    "score_semantic": search.score_semantic,
                    "retrieval_highlight_terms": search.retrieval_highlight_terms,
                    "aidp_metadata": search.aidp_metadata,
                    "aidp_source_reference": search.aidp_source_reference,
                    "published_date": search.published_date,
                    "cite_index": search.cite_index,
                    "search_type": search.search_type,
                    "tool_sign": search.tool_sign,
                    "delete_flag": "N",
                }
                if user_id:
                    search_data = add_creation_tracking(search_data, user_id)
                session.execute(insert(ConversationSourceSearch).values(**search_data))

        for old_message_id, images in images_by_message.items():
            for image in images:
                image_data = {
                    "message_id": message_id_map[old_message_id],
                    "conversation_id": new_conversation_id,
                    "unit_id": (
                        unit_id_map.get(int(image.unit_id))
                        if image.unit_id is not None and int(image.unit_id) in copied_unit_ids
                        else None
                    ),
                    "image_url": image.image_url,
                    "cite_index": image.cite_index,
                    "search_type": image.search_type,
                    "delete_flag": "N",
                }
                if user_id:
                    image_data = add_creation_tracking(image_data, user_id)
                session.execute(insert(ConversationSourceImage).values(**image_data))

        return {
            "conversation_id": new_conversation_id,
            "conversation_title": new_conversation.conversation_title,
            "agent_id": new_conversation.agent_id,
            "chat_mode": new_conversation.chat_mode or "execution",
            "knowledge_scope": new_conversation.knowledge_scope,
            "runtime_metadata": strip_reserved_runtime_metadata_fields(new_conversation.runtime_metadata),
            "runtime_metadata_version": new_conversation.runtime_metadata_version or 0,
            "workbench_config": (
                new_conversation.workbench_config
                if isinstance(getattr(new_conversation, "workbench_config", None), dict)
                else None
            ),
            "workbench_config_version": (
                new_conversation.workbench_config_version
                if isinstance(getattr(new_conversation, "workbench_config_version", None), int)
                else 0
            ),
            "create_time": int(new_conversation.create_time),
            "update_time": int(new_conversation.update_time),
            "branched_message_count": len(branch_rows),
        }


def _completed_turn_checkpoint(session, parent, checkpoint):
    """Resolve a Runtime proposal only inside its authorized completed projection transaction."""
    from contracts.agentos import CompletedTurnHistoryCheckpointCandidate

    candidate = CompletedTurnHistoryCheckpointCandidate.model_validate(checkpoint)
    prior = session.scalar(select(ConversationMessage.message_id).where(
        ConversationMessage.conversation_id == parent.conversation_id,
        ConversationMessage.message_role == "assistant", ConversationMessage.delete_flag == "N",
        ConversationMessage.message_index < parent.message_index)
        .order_by(desc(ConversationMessage.message_index)).limit(1))
    if prior != candidate.history_tail_message_id:
        raise HistorySummaryPersistenceError("completed-turn history boundary changed")
    checkpoints = session.execute(select(ConversationMessageUnit.unit_id, ConversationMessageUnit.unit_content,
                                         ConversationMessage.message_id)
        .join(ConversationMessage, ConversationMessage.message_id == ConversationMessageUnit.message_id)
        .where(ConversationMessageUnit.conversation_id == parent.conversation_id,
            ConversationMessage.conversation_id == parent.conversation_id,
            ConversationMessageUnit.unit_type == HISTORY_SUMMARY_UNIT_TYPE,
            ConversationMessageUnit.unit_status == "completed", ConversationMessageUnit.delete_flag == "N",
            ConversationMessage.status == "completed", ConversationMessage.delete_flag == "N",
            ConversationMessage.message_index < parent.message_index)
        .order_by(desc(ConversationMessage.message_index), desc(ConversationMessageUnit.unit_index))).all()
    latest = next((row.unit_id for row in checkpoints
                   if (parsed := _parse_history_summary_content(row.unit_content))
                   and parsed["covered_through_message_id"] == row.message_id), None)
    if latest != candidate.previous_summary_unit_id:
        raise HistorySummaryPersistenceError("completed-turn previous checkpoint changed")
    return {"summary": candidate.summary, "covered_through_message_id": parent.message_id,
            "previous_summary_unit_id": candidate.previous_summary_unit_id, "trigger": candidate.trigger}


def persist_assistant_run_batch(
    message_id: int,
    conversation_id: int,
    message_content: str,
    terminal_status: str,
    message_units: List[Dict[str, Any]],
    search_records: List[Dict[str, Any]],
    image_urls: List[str],
    skill_files: List[Dict[str, Any]],
    automation_proposals: List[Dict[str, Any]],
    user_id: str,
    tenant_id: str,
    projection_run_id: str | None = None,
    *, db_session=None, history_checkpoints: list[dict] | None = None,
) -> Dict[int, int]:
    """Persist one completed assistant stream in a single transaction.

    The assistant parent row is created before streaming starts. This function
    performs the only normal-path commit after streaming: it inserts all message
    units and sources, links automation proposal cards, attaches generated files,
    and moves the parent row to its terminal status.

    Returns:
        Mapping from unit_index to the generated unit_id.
    """
    if history_checkpoints and projection_run_id is None:
        raise ValueError("History checkpoints require a run projection receipt")
    if terminal_status not in {"completed", "failed", "stopped"}:
        raise ValueError(f"Unsupported assistant terminal status: {terminal_status}")

    message_id = int(message_id)
    conversation_id = int(conversation_id)

    payload_digest = None
    if projection_run_id is not None:
        if not re.fullmatch(RUN_ID_PATTERN, projection_run_id):
            raise ValueError("Invalid assistant projection run ID")
        from management.db.conversation.projection_receipt import (
            ConversationProjectionReceipt,
            find_projection_receipts,
            projection_payload_digest,
        )
        from infrastructure.rdb.conversation_state import tenant_membership_matches

        digest_payload = {
            "message_content": message_content or "",
            "terminal_status": terminal_status,
            "message_units": message_units,
            "search_records": search_records,
            "image_urls": image_urls,
            "skill_files": skill_files,
            "automation_proposals": automation_proposals,
        }
        if history_checkpoints:
            digest_payload["history_checkpoints"] = history_checkpoints
        payload_digest = projection_payload_digest(digest_payload)

    with (get_db_session() if db_session is None else get_db_session(db_session)) as session:
        if projection_run_id is not None and not tenant_membership_matches(session, user_id, tenant_id):
            raise ValueError("Conversation does not exist or is not accessible")
        # Match deletion's conversation-before-message lock order and reject
        # finalization if deletion committed while this locking read waited.
        _lock_projection_conversation(session, conversation_id, user_id)

        parent = session.execute(
            select(ConversationMessage)
            .where(
                ConversationMessage.message_id == message_id,
                ConversationMessage.conversation_id == conversation_id,
                ConversationMessage.message_role == "assistant",
                ConversationMessage.created_by == user_id,
                ConversationMessage.delete_flag == "N",
            )
            .with_for_update()
        ).scalar_one_or_none()
        if parent is None:
            raise ValueError("Assistant streaming message does not exist or is not accessible")
        if projection_run_id is not None:
            receipts = find_projection_receipts(session, projection_run_id, message_id)
            if receipts:
                existing = receipts[0]
                if (
                    len(receipts) == 1
                    and existing.run_id == projection_run_id
                    and existing.message_id == message_id
                    and existing.tenant_id == tenant_id
                    and existing.created_by == user_id
                    and existing.payload_sha256 == payload_digest
                    and parent.status == terminal_status
                ):
                    return {int(index): unit_id for index, unit_id in existing.unit_ids.items()}
                raise ValueError("Assistant projection conflicts with a committed run")
        if parent.status != "streaming":
            raise ValueError(f"Assistant message is already finalized with status {parent.status}")

        # Receipts fingerprint the original projection so pre-upgrade runs can be replayed.
        stored_units = _compact_native_thinking_units(message_units)
        unit_rows: List[Dict[str, Any]] = []
        for unit in stored_units:
            unit_rows.append(
                add_creation_tracking(
                    {
                        "message_id": message_id,
                        "conversation_id": conversation_id,
                        "unit_index": int(unit["unit_index"]),
                        "unit_type": unit["unit_type"],
                        "unit_content": _serialize_unit_content(unit.get("unit_content", "")),
                        "unit_status": "completed",
                        "tool_call_id": unit.get("tool_call_id"),
                        "invocation_id": unit.get("invocation_id"),
                        "delete_flag": "N",
                    },
                    user_id,
                )
            )

        unit_id_by_index: Dict[int, int] = {}
        if unit_rows:
            inserted_units = session.execute(
                insert(ConversationMessageUnit).returning(
                    ConversationMessageUnit.unit_id,
                    ConversationMessageUnit.unit_index,
                ),
                unit_rows,
            ).all()
            unit_id_by_index = {int(row.unit_index): int(row.unit_id) for row in inserted_units}

        source_rows: List[Dict[str, Any]] = []
        for record in search_records:
            unit_index = int(record["unit_index"])
            unit_id = unit_id_by_index.get(unit_index)
            if unit_id is None:
                raise ValueError(f"Search source references missing unit_index {unit_index}")
            source_rows.append(
                add_creation_tracking(
                    {
                        "message_id": message_id,
                        "conversation_id": conversation_id,
                        "unit_id": unit_id,
                        "source_type": record.get("source_type", ""),
                        "source_title": record.get("source_title", ""),
                        "source_location": record.get("source_location", ""),
                        "source_content": record.get("source_content", ""),
                        "score_overall": record.get("score_overall"),
                        "score_accuracy": record.get("score_accuracy"),
                        "score_semantic": record.get("score_semantic"),
                        "retrieval_highlight_terms": record.get("retrieval_highlight_terms"),
                        "aidp_metadata": record.get("aidp_metadata"),
                        "aidp_source_reference": record.get("aidp_source_reference"),
                        "published_date": record.get("published_date"),
                        "cite_index": record.get("cite_index"),
                        "search_type": record.get("search_type"),
                        "tool_sign": record.get("tool_sign", ""),
                        "delete_flag": "N",
                    },
                    user_id,
                )
            )
        if source_rows:
            session.execute(insert(ConversationSourceSearch), source_rows)

        unique_image_urls = list(dict.fromkeys(url for url in image_urls if url))
        if unique_image_urls:
            image_rows = [
                add_creation_tracking(
                    {
                        "message_id": message_id,
                        "conversation_id": conversation_id,
                        "image_url": image_url,
                        "delete_flag": "N",
                    },
                    user_id,
                )
                for image_url in unique_image_urls
            ]
            session.execute(insert(ConversationSourceImage), image_rows)

        if automation_proposals:
            pass

        for proposal_link in automation_proposals:
            unit_index = int(proposal_link["unit_index"])
            unit_id = unit_id_by_index.get(unit_index)
            if unit_id is None:
                raise ValueError(f"Automation proposal references missing unit_index {unit_index}")
            proposal = session.execute(
                select(AgentAutomationProposal)
                .where(
                    AgentAutomationProposal.proposal_id == int(proposal_link["proposal_id"]),
                    AgentAutomationProposal.tenant_id == tenant_id,
                    AgentAutomationProposal.user_id == user_id,
                    AgentAutomationProposal.delete_flag == "N",
                )
                .with_for_update()
            ).scalar_one_or_none()
            if proposal is None:
                raise ValueError("Automation proposal does not exist or is not accessible")
            proposed_task = dict(proposal.proposed_task or {})
            proposed_task["_conversation_message_id"] = message_id
            proposed_task["_conversation_unit_id"] = unit_id
            proposal.proposed_task = proposed_task
            proposal.updated_by = user_id
            proposal.update_time = func.current_timestamp()

        if skill_files:
            existing_files = parent.minio_files
            if isinstance(existing_files, str) and existing_files:
                try:
                    existing_files = json.loads(existing_files)
                except (TypeError, json.JSONDecodeError):
                    existing_files = []
            if not isinstance(existing_files, list):
                existing_files = []
            parent.minio_files = json.dumps(
                [*existing_files, *skill_files],
                ensure_ascii=False,
            )

        parent.message_content = message_content or ""
        parent.status = terminal_status
        parent.updated_by = user_id
        parent.update_time = func.current_timestamp()
        if history_checkpoints:
            session.flush()
        for checkpoint in history_checkpoints or ():
            try:
                with session.begin_nested():
                    if checkpoint.get("coverage_scope") == "current_completed_turn":
                        if terminal_status != "completed" or any(
                                unit.get("unit_type") == "human_interaction" for unit in message_units):
                            continue
                        checkpoint = _completed_turn_checkpoint(session, parent, checkpoint)
                    save_history_summary(
                        conversation_id, user_id, tenant_id, db_session=session, **checkpoint,
                    )
            except (HistorySummaryPersistenceError, SQLAlchemyError, ValueError) as exc:
                logger.warning("Unable to save history checkpoint conversation=%s error=%s",
                               conversation_id, type(exc).__name__)

        if message_content or any(
            unit.get("unit_type") not in {HISTORY_SUMMARY_UNIT_TYPE, "history_summary_candidate"}
            and unit.get("unit_content")
            for unit in message_units
        ):
            _touch_conversation_activity(session, conversation_id, user_id)

        if projection_run_id is not None:
            session.add(ConversationProjectionReceipt(
                run_id=projection_run_id,
                message_id=message_id,
                tenant_id=tenant_id,
                payload_sha256=payload_digest,
                unit_ids={str(index): unit_id for index, unit_id in unit_id_by_index.items()},
                created_by=user_id,
                updated_by=user_id,
            ))

        return unit_id_by_index



def fail_unfinished_assistant_projection(message_id: int, status: str, user_id: str, *, tenant_id: str) -> None:
    """Preserve a committed projection if the sender lost the commit response."""
    from infrastructure.rdb.conversation_state import tenant_membership_matches

    with get_db_session() as session:
        if not tenant_membership_matches(session, user_id, tenant_id):
            return
        session.execute(
            update(ConversationMessage)
            .where(
                ConversationMessage.message_id == message_id,
                ConversationMessage.created_by == user_id,
                ConversationMessage.message_role == "assistant",
                ConversationMessage.status == "streaming",
                ConversationMessage.delete_flag == "N",
            )
            .values(status=status, updated_by=user_id, update_time=func.current_timestamp())
        )


def create_message_unit(
    message_id: int,
    conversation_id: int,
    unit_index: int,
    unit_type: str,
    unit_content: Any,
    user_id: Optional[str] = None,
    unit_status: str = "completed",
    tool_call_id: Optional[str] = None,
    invocation_id: Optional[str] = None,
    *,
    db_session=None,
) -> int:
    """
    Insert a single ConversationMessageUnit row.

    Args:
        message_id: Message ID (integer)
        conversation_id: Conversation ID (integer)
        unit_index: Sequence number for frontend display sorting
        unit_type: Type of the unit (e.g. "model_output_code", "final_answer")
        unit_content: Complete content of the unit
        user_id: Reserved parameter for created_by and updated_by fields
        unit_status: Lifecycle status (streaming / completed)
        tool_call_id: Unique ID of the originating tool invocation. None for
            units that are not tied to a specific tool call. The frontend uses
            this field to attribute side-channel output in parallel execution.
        invocation_id: Identifies which sub-agent invocation produced this unit.
            Used by the frontend history adapter to route deep-thinking /
            reasoning chunks into the correct nested sub-agent card.

    Returns:
        int: Newly created unit ID (auto-increment ID)
    """
    with (get_db_session() if db_session is None else get_db_session(db_session)) as session:
        message_id = int(message_id)
        conversation_id = int(conversation_id)
        unit_index = int(unit_index)
        row_data = {
            "message_id": message_id,
            "conversation_id": conversation_id,
            "unit_index": unit_index,
            "unit_type": unit_type,
            "unit_content": _serialize_unit_content(unit_content),
            "unit_status": unit_status,
            "tool_call_id": tool_call_id,
            "invocation_id": invocation_id,
            "delete_flag": "N",
        }
        if user_id:
            row_data["created_by"] = user_id
            row_data["updated_by"] = user_id

        stmt = insert(ConversationMessageUnit).values(**row_data).returning(ConversationMessageUnit.unit_id)
        result = session.execute(stmt)
        return result.scalar_one()


def update_conversation_message_status(message_id: int, status: str, user_id: Optional[str] = None) -> None:
    """
    Update the lifecycle status of a conversation message.

    Args:
        message_id: Message ID (integer)
        status: New status (pending / streaming / completed / failed / stopped)
        user_id: Reserved parameter for updated_by field
    """
    with get_db_session() as session:
        message_id = int(message_id)
        update_data = {
            "status": status,
            "update_time": func.current_timestamp(),
        }
        if user_id:
            update_data = add_update_tracking(update_data, user_id)
        session.execute(
            update(ConversationMessage)
            .where(ConversationMessage.message_id == message_id, ConversationMessage.delete_flag == "N")
            .values(update_data)
        )


def checkpoint_creator_message(
    message_id: int, conversation_id: int, user_id: str,
    units: List[Dict[str, Any]], content: str, status: str = "streaming",
) -> None:
    """Append an owned creator checkpoint and its status in one transaction."""
    if status not in {"streaming", "completed", "failed", "stopped"}:
        raise ValueError("Invalid creator checkpoint status")
    with get_db_session() as session:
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
            _touch_conversation_activity(session, conversation_id, user_id)


def update_conversation_message_content(message_id: int, content: str, user_id: Optional[str] = None) -> None:
    """
    Update the message_content field of a conversation message.

    Args:
        message_id: Message ID (integer)
        content: New content text
        user_id: Reserved parameter for updated_by field
    """
    with get_db_session() as session:
        message_id = int(message_id)
        update_data = {
            "message_content": content,
            "update_time": func.current_timestamp(),
        }
        if user_id:
            update_data = add_update_tracking(update_data, user_id)
        session.execute(
            update(ConversationMessage)
            .where(ConversationMessage.message_id == message_id, ConversationMessage.delete_flag == "N")
            .values(update_data)
        )


def update_message_unit_status(unit_id: int, status: str, user_id: Optional[str] = None) -> None:
    """
    Update the unit_status field of a message unit.

    Args:
        unit_id: Unit ID (integer)
        status: New status (streaming / completed)
        user_id: Reserved parameter for updated_by field
    """
    with get_db_session() as session:
        unit_id = int(unit_id)
        update_data = {
            "unit_status": status,
            "update_time": func.current_timestamp(),
        }
        if user_id:
            update_data = add_update_tracking(update_data, user_id)
        session.execute(
            update(ConversationMessageUnit)
            .where(ConversationMessageUnit.unit_id == unit_id, ConversationMessageUnit.delete_flag == "N")
            .values(update_data)
        )


def update_message_unit_content(unit_id: int, content: Any, user_id: Optional[str] = None) -> None:
    """
    Update the unit_content field of a message unit.

    Args:
        unit_id: Unit ID (integer)
        content: New content text
        user_id: Reserved parameter for updated_by field
    """
    with get_db_session() as session:
        unit_id = int(unit_id)
        update_data = {
            "unit_content": _serialize_unit_content(content),
            "update_time": func.current_timestamp(),
        }
        if user_id:
            update_data = add_update_tracking(update_data, user_id)
        session.execute(
            update(ConversationMessageUnit)
            .where(ConversationMessageUnit.unit_id == unit_id, ConversationMessageUnit.delete_flag == "N")
            .values(update_data)
        )


def get_conversation(
    conversation_id: int,
    user_id: Optional[str] = None,
    tenant_id: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """
    Get conversation details

    Args:
        conversation_id: Conversation ID (integer)
        user_id: User that must own the conversation
        tenant_id: Tenant that the owning user must currently belong to

    Returns:
        Optional[Dict[str, Any]]: Conversation details, or None if it doesn't exist
    """
    if tenant_id and not user_id:
        raise ValueError("user_id is required when tenant_id is provided")
    if tenant_id:
        user_tenant = _get_user_tenant(user_id)
        if not user_tenant or _get_effective_tenant_id(user_tenant) != tenant_id:
            return None

    with get_db_session() as session:
        # Ensure conversation_id is integer type
        conversation_id = int(conversation_id)

        # Build the query statement
        stmt = select(ConversationRecord).where(
            ConversationRecord.conversation_id == conversation_id, ConversationRecord.delete_flag == "N"
        )

        if user_id:
            stmt = stmt.where(ConversationRecord.created_by == user_id)
        # Execute the query
        record = session.scalars(stmt).first()
        if record is None:
            return None
        conversation = as_dict(record)
        if "runtime_metadata" in conversation:
            conversation["runtime_metadata"] = strip_reserved_runtime_metadata_fields(conversation["runtime_metadata"])
        return conversation


def resolve_conversation_runtime_metadata(
    conversation_id: int,
    user_id: str,
    request_metadata: Optional[Dict[str, Any]],
    update_requested: bool,
    expected_version: Optional[int] = None,
) -> Dict[str, Any]:
    """Atomically resolve and optionally replace conversation runtime metadata."""

    with get_db_session() as session:
        stmt = (
            select(ConversationRecord)
            .where(
                ConversationRecord.conversation_id == int(conversation_id),
                ConversationRecord.created_by == user_id,
                ConversationRecord.delete_flag == "N",
            )
            .with_for_update()
        )
        record = session.scalars(stmt).first()
        if record is None:
            raise ConversationNotFoundError("Conversation not found")

        current_version = int(record.runtime_metadata_version or 0)
        if update_requested:
            if expected_version is not None and expected_version != current_version:
                raise RuntimeMetadataVersionConflict(current_version)
            record.runtime_metadata = deepcopy(strip_reserved_runtime_metadata_fields(request_metadata))
            record.runtime_metadata_version = current_version + 1
            record.updated_by = user_id
            record.update_time = func.current_timestamp()
            session.flush()

        return {
            "runtime_metadata": deepcopy(strip_reserved_runtime_metadata_fields(record.runtime_metadata)),
            "runtime_metadata_version": int(record.runtime_metadata_version or 0),
        }


def _assert_workbench_topology(record, config: Dict[str, Any]) -> None:
    """Keep entrypoint and creation workflows stable while allowing chat mounts to change."""
    current = record.workbench_config
    if not isinstance(current, dict) or current.get("schema_version") != 4:
        raise WorkbenchError("WORKBENCH_CONVERSATION_REQUIRED", status_code=409)
    creation_modes = {"skill_create", "agent_create"}
    if current.get("mode") in creation_modes or config.get("mode") in creation_modes:
        if current.get("mode") != config.get("mode"):
            raise WorkbenchError("WORKBENCH_TOPOLOGY_LOCKED")


def replace_conversation_workbench_config(
    conversation_id: int,
    user_id: str,
    config: Dict[str, Any],
    expected_version: int,
    only_if_changed: bool = False,
) -> Dict[str, Any]:
    """Atomically replace canonical Workbench config and compatibility projections."""

    with get_db_session() as session:
        stmt = (
            select(ConversationRecord)
            .where(
                ConversationRecord.conversation_id == int(conversation_id),
                ConversationRecord.created_by == user_id,
                ConversationRecord.delete_flag == "N",
            )
            .with_for_update()
        )
        record = session.scalars(stmt).first()
        if record is None:
            raise ConversationNotFoundError("Conversation not found")

        current_version = int(record.workbench_config_version or 0)
        if expected_version != current_version:
            raise WorkbenchConfigVersionConflict(
                current_version,
                deepcopy(record.workbench_config),
            )

        _assert_workbench_topology(record, config)
        normalized = deepcopy(config)
        if only_if_changed and normalized == record.workbench_config:
            return {
                "workbench_config": deepcopy(record.workbench_config),
                "workbench_config_version": current_version,
                "agent_id": record.agent_id,
                "knowledge_scope": deepcopy(record.knowledge_scope),
            }
        projected_scope = deepcopy(normalized.get("knowledge_scope"))

        record.workbench_config = normalized
        record.workbench_config_version = current_version + 1
        record.knowledge_scope = projected_scope
        record.updated_by = user_id
        record.update_time = func.current_timestamp()
        session.flush()

        return {
            "workbench_config": deepcopy(record.workbench_config),
            "workbench_config_version": int(record.workbench_config_version),
            "agent_id": record.agent_id,
            "knowledge_scope": deepcopy(record.knowledge_scope),
        }


def replace_conversation_workbench_and_metadata(
    conversation_id: int,
    user_id: str,
    config: Dict[str, Any],
    expected_config_version: int,
    metadata: Dict[str, Any],
    expected_metadata_version: Optional[int],
) -> Dict[str, Any]:
    """Preflight and replace both independent runtime declarations atomically."""

    with get_db_session() as session:
        stmt = (
            select(ConversationRecord)
            .where(
                ConversationRecord.conversation_id == int(conversation_id),
                ConversationRecord.created_by == user_id,
                ConversationRecord.delete_flag == "N",
            )
            .with_for_update()
        )
        record = session.scalars(stmt).first()
        if record is None:
            raise ConversationNotFoundError("Conversation not found")

        current_config_version = int(record.workbench_config_version or 0)
        current_metadata_version = int(record.runtime_metadata_version or 0)
        if expected_config_version != current_config_version:
            raise WorkbenchConfigVersionConflict(
                current_config_version,
                deepcopy(record.workbench_config),
            )
        if expected_metadata_version is not None and expected_metadata_version != current_metadata_version:
            raise RuntimeMetadataVersionConflict(current_metadata_version)

        _assert_workbench_topology(record, config)
        normalized = deepcopy(config)
        config_changed = normalized != record.workbench_config
        record.workbench_config = normalized
        record.workbench_config_version = current_config_version + int(config_changed)
        record.knowledge_scope = deepcopy(normalized.get("knowledge_scope"))
        record.runtime_metadata = deepcopy(strip_reserved_runtime_metadata_fields(metadata))
        record.runtime_metadata_version = current_metadata_version + 1
        record.updated_by = user_id
        record.update_time = func.current_timestamp()
        session.flush()
        return {
            "workbench_config": deepcopy(record.workbench_config),
            "workbench_config_version": int(record.workbench_config_version),
            "agent_id": record.agent_id,
            "knowledge_scope": deepcopy(record.knowledge_scope),
            "runtime_metadata": deepcopy(strip_reserved_runtime_metadata_fields(record.runtime_metadata)),
            "runtime_metadata_version": int(record.runtime_metadata_version),
        }


def get_conversation_messages(conversation_id: int) -> List[Dict[str, Any]]:
    """
    Get all messages in a conversation

    Args:
        conversation_id: Conversation ID (integer)

    Returns:
        List[Dict[str, Any]]: List of messages, sorted by message_index
    """
    with get_db_session() as session:
        # Ensure conversation_id is of integer type
        conversation_id = int(conversation_id)

        # Build the query statement
        stmt = (
            select(ConversationMessage)
            .where(ConversationMessage.conversation_id == conversation_id, ConversationMessage.delete_flag == "N")
            .order_by(asc(ConversationMessage.message_index), asc(ConversationMessage.message_id))
        )

        # Execute the query
        records = session.scalars(stmt).all()

        # Convert SQLAlchemy model instances to dictionaries
        return list(map(as_dict, records))


def get_message_units(message_id: int) -> List[Dict[str, Any]]:
    """
    Get all units of a message

    Args:
        message_id: Message ID (integer)

    Returns:
        List[Dict[str, Any]]: List of message units, sorted by unit_index
    """
    with get_db_session() as session:
        # Ensure message_id is integer type
        message_id = int(message_id)

        # Build the query statement
        stmt = (
            select(ConversationMessageUnit)
            .where(ConversationMessageUnit.message_id == message_id, ConversationMessageUnit.delete_flag == "N")
            .order_by(asc(ConversationMessageUnit.unit_index))
        )

        # Execute the query
        records = session.scalars(stmt).all()

        # Convert SQLAlchemy model instances to dictionaries
        return list(map(as_dict, records))


def get_units_by_message(message_id: int) -> List[Dict[str, Any]]:
    """Query all completed units for a given assistant message.

    Returns a list of dicts with keys: unit_id, unit_type, unit_content,
    unit_index, message_id.  Used by the per-turn external memory supplement.
    """
    with get_db_session() as session:
        message_id = int(message_id)

        stmt = (
            select(
                ConversationMessageUnit.unit_id,
                ConversationMessageUnit.unit_type,
                ConversationMessageUnit.unit_content,
                ConversationMessageUnit.unit_index,
                ConversationMessageUnit.message_id,
            )
            .where(
                ConversationMessageUnit.message_id == message_id,
                ConversationMessageUnit.unit_status == "completed",
                ConversationMessageUnit.delete_flag == "N",
            )
            .order_by(ConversationMessageUnit.unit_index.asc())
        )
        results = session.execute(stmt).all()
        return [
            {
                "unit_id": r.unit_id,
                "unit_type": r.unit_type,
                "unit_content": r.unit_content,
                "unit_index": r.unit_index,
                "message_id": r.message_id,
            }
            for r in results
        ]


def get_conversation_list(
    user_id: Optional[str] = None,
    limit: Optional[int] = None,
    offset: int = 0,
) -> List[Dict[str, Any]]:
    """Return owned live histories ordered by committed message activity."""
    with get_db_session() as session:
        activity = _activity_time_expression()
        statement = select(
            ConversationRecord.conversation_id,
            ConversationRecord.conversation_title,
            ConversationRecord.agent_id,
            ConversationRecord.chat_mode,
            (func.extract("epoch", ConversationRecord.create_time) * 1000).label("create_time"),
            (func.extract("epoch", ConversationRecord.update_time) * 1000).label("update_time"),
            (func.extract("epoch", activity) * 1000).label("last_activity_time"),
        ).where(ConversationRecord.delete_flag == "N").order_by(
            desc(activity), desc(ConversationRecord.conversation_id),
        )
        if user_id:
            statement = statement.where(ConversationRecord.created_by == user_id)
        if limit is not None:
            statement = statement.limit(limit)
        if offset:
            statement = statement.offset(offset)
        result = []
        for row in session.execute(statement):
            item = as_dict(row)
            for field in ("create_time", "update_time", "last_activity_time"):
                item[field] = int(item.get(field) or item["create_time"])
            item["chat_mode"] = item.get("chat_mode") or "execution"
            result.append(item)
        return result


def get_conversation_list_page(
    user_id: str,
    today_start_ms: int,
    week_start_ms: int,
    limit: Optional[int] = None,
    offset: int = 0,
    conversation_type: Optional[str] = None,
    cursor: Optional[str] = None,
    creator_agent_id: Optional[int] = None,
    creator_target: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Return activity-ordered histories with full-scope bucket counts.

    An optional keyset cursor avoids offset drift as older conversations gain
    new activity. The legacy offset contract remains available.
    """
    if conversation_type not in (None, "agent_chat", "workbench"):
        raise ValueError("Invalid conversation type")
    if cursor is not None and offset:
        raise ValueError("Conversation cursor cannot be combined with offset")
    if (creator_agent_id is None) != (creator_target is None):
        raise ValueError("Creator executor and target must be supplied together")
    boundary = decode_activity_cursor(cursor) if cursor is not None else None
    with get_db_session() as session:
        activity = _activity_time_expression()
        activity_ms = func.extract("epoch", activity) * 1000
        scope = select(
            ConversationRecord.conversation_id,
            ConversationRecord.conversation_title,
            ConversationRecord.agent_id,
            ConversationRecord.chat_mode,
            activity.label("activity_time"),
            activity_ms.label("last_activity_time"),
            (func.extract("epoch", ConversationRecord.create_time) * 1000).label("create_time"),
            (func.extract("epoch", ConversationRecord.update_time) * 1000).label("update_time"),
            func.count().over().label("total"),
            func.count().filter(activity_ms >= today_start_ms).over().label("today"),
            func.count().filter(activity_ms < today_start_ms, activity_ms >= week_start_ms).over().label("last_7_days"),
            func.count().filter(activity_ms < week_start_ms).over().label("older"),
        ).where(
            ConversationRecord.delete_flag == "N",
            ConversationRecord.created_by == user_id,
        )
        if conversation_type == "workbench":
            scope = scope.where(is_workbench_history())
        elif conversation_type == "agent_chat":
            scope = scope.where(~is_workbench_history())
        if creator_agent_id is not None:
            scope = scope.where(
                ConversationRecord.agent_id == creator_agent_id,
                ConversationRecord.target == creator_target,
            )
        rows = scope.subquery()
        statement = select(rows).order_by(rows.c.activity_time.desc(), rows.c.conversation_id.desc())
        if boundary:
            moment, identity = boundary
            moment = moment.replace(tzinfo=None)
            statement = statement.where(or_(
                rows.c.activity_time < moment,
                and_(rows.c.activity_time == moment, rows.c.conversation_id < identity),
            ))
        if limit is not None:
            statement = statement.limit(limit + 1)
        if offset:
            statement = statement.offset(offset)
        records = list(session.execute(statement))
        metadata = {
            name: int(getattr(records[0], name) or 0) if records else 0
            for name in ("total", "today", "last_7_days", "older")
        }
        if not records and (boundary or offset):
            # A live cursor can be exhausted after histories move to the head.
            # Counts still describe the authenticated scope, not the empty tail.
            counts = session.execute(select(*(
                func.coalesce(func.max(getattr(rows.c, name)), 0).label(name)
                for name in metadata
            ))).one()
            metadata = {name: int(getattr(counts, name)) for name in metadata}
        has_more = limit is not None and len(records) > limit
        visible = records[:limit] if limit is not None else records
        items = [{
            "conversation_id": row.conversation_id,
            "conversation_title": row.conversation_title,
            "agent_id": row.agent_id,
            "chat_mode": row.chat_mode or "execution",
            "create_time": int(row.create_time),
            "update_time": int(row.update_time),
            "last_activity_time": int(row.last_activity_time),
        } for row in visible]
        next_cursor = (
            encode_activity_cursor(visible[-1].activity_time, visible[-1].conversation_id)
            if has_more and visible else None
        )
        return {"items": items, "metadata": metadata, "next_cursor": next_cursor}


def update_conversation_agent_id(conversation_id: int, agent_id: int, user_id: Optional[str] = None) -> bool:
    """
    Update the agent associated with a conversation.

    Args:
        conversation_id: Conversation ID (integer)
        agent_id: Latest agent ID used by this conversation
        user_id: Reserved parameter for updated_by field

    Returns:
        bool: Whether the operation was successful
    """
    with get_db_session() as session:
        conversation_id = int(conversation_id)
        update_data = {
            "agent_id": int(agent_id),
            "update_time": func.current_timestamp(),
        }
        if user_id:
            update_data = add_update_tracking(update_data, user_id)

        stmt = (
            update(ConversationRecord)
            .where(ConversationRecord.conversation_id == conversation_id, ConversationRecord.delete_flag == "N")
            .values(update_data)
        )

        result = session.execute(stmt)
        return result.rowcount > 0


def rebind_conversation_agent_id(conversation_id: int, expected_agent_id: int, agent_id: int, user_id: str) -> bool:
    """Rebind an owned creation conversation only if its Agent has not changed."""
    with get_db_session() as session:
        result = session.execute(
            update(ConversationRecord)
            .where(
                ConversationRecord.conversation_id == conversation_id,
                ConversationRecord.created_by == user_id,
                ConversationRecord.agent_id == expected_agent_id,
                ConversationRecord.delete_flag == "N",
            )
            .values(agent_id=agent_id, update_time=func.current_timestamp(), updated_by=user_id)
        )
        return result.rowcount == 1


# Allowed values for conversation_record_t.chat_mode. Anything outside this set
# is rejected at the service boundary so the column never stores free-form text.


def update_conversation_chat_mode(
    conversation_id: int,
    chat_mode: str,
    user_id: Optional[str] = None,
) -> bool:
    """
    Update the persisted UI chat mode of a conversation.

    Args:
        conversation_id: Conversation ID (integer)
        chat_mode: New mode. Must be one of 'planning' or 'execution'.
        user_id: Reserved parameter for updated_by field

    Returns:
        bool: Whether the operation was successful
    """
    if chat_mode not in CHAT_MODE_VALUES:
        raise ValueError(f"Invalid chat_mode '{chat_mode}'. Allowed values: {sorted(CHAT_MODE_VALUES)}")

    with get_db_session() as session:
        conversation_id = int(conversation_id)
        update_data = {
            "chat_mode": chat_mode,
            "update_time": func.current_timestamp(),
        }
        if user_id:
            update_data = add_update_tracking(update_data, user_id)

        stmt = (
            update(ConversationRecord)
            .where(
                ConversationRecord.conversation_id == conversation_id,
                ConversationRecord.delete_flag == "N",
            )
            .values(update_data)
        )

        result = session.execute(stmt)
        return result.rowcount > 0


def update_conversation_knowledge_scope(
    conversation_id: int,
    knowledge_scope: Optional[Dict[str, Any]],
    user_id: str,
) -> bool:
    """Replace the desired knowledge scope for a user-owned conversation."""
    with get_db_session() as session:
        update_data = add_update_tracking(
            {
                "knowledge_scope": knowledge_scope,
                "update_time": func.current_timestamp(),
            },
            user_id,
        )
        stmt = (
            update(ConversationRecord)
            .where(
                ConversationRecord.conversation_id == int(conversation_id),
                ConversationRecord.created_by == user_id,
                ConversationRecord.delete_flag == "N",
            )
            .values(update_data)
        )
        result = session.execute(stmt)
        return result.rowcount > 0


def rename_conversation(
    conversation_id: int,
    new_title: str,
    user_id: Optional[str] = None,
    *,
    expected_snapshot: Optional[Dict[str, Any]] = None,
) -> bool:
    """
    Rename a conversation

    Args:
        conversation_id: Conversation ID (integer)
        new_title: New conversation title
        user_id: Reserved parameter for updated_by field

    Returns:
        bool: Whether the operation was successful
    """
    with get_db_session() as session:
        # Ensure conversation_id is of integer type
        conversation_id = int(conversation_id)

        # Prepare update data with UTF-8 encoding for title
        update_data = {
            "conversation_title": new_title,
            "title_version": ConversationRecord.title_version + 1,
            "update_time": func.current_timestamp()
        }
        update_data = db_client.clean_string_values(update_data)
        if user_id:
            update_data = add_update_tracking(update_data, user_id)

        # Build the update statement
        stmt = update(ConversationRecord).where(
            ConversationRecord.conversation_id == conversation_id, ConversationRecord.delete_flag == "N"
        )
        if expected_snapshot is not None:
            # Title revisions detect same-title and rename-back changes without
            # treating unrelated activity or audit updates as rename conflicts.
            stmt = stmt.where(
                ConversationRecord.created_by == user_id,
                ConversationRecord.conversation_title == expected_snapshot["conversation_title"],
                ConversationRecord.title_version == expected_snapshot["title_version"],
            )
        stmt = stmt.values(update_data)

        # Execute the update statement
        result = session.execute(stmt)

        # Check if any rows were affected
        return result.rowcount > 0


def delete_conversation(conversation_id: int, user_id: Optional[str] = None) -> bool:
    """
    Delete a conversation owned by the user (soft delete, cascading)

    Only a conversation whose created_by matches user_id is affected. Child
    rows cascade by conversation_id, and only when the owned conversation
    row itself matched, so a caller passing an id it does not own cannot
    touch another user's data (aligned with delete_conversations_batch).
    A None user_id matches no row (created_by = NULL never compares equal),
    so the call is a safe no-op; callers must pass the authenticated owner.

    Args:
        conversation_id: Conversation ID (integer)
        user_id: Conversation owner and updated_by value

    Returns:
        bool: Whether the operation was successful
    """
    with get_db_session() as session:
        # Ensure conversation_id is of integer type
        conversation_id = int(conversation_id)

        # Prepare update data
        update_data = {"delete_flag": "Y", "update_time": func.current_timestamp()}
        if user_id:
            update_data = add_update_tracking(update_data, user_id)

        # 1. Mark conversation as deleted (ownership filter: created_by == user_id).
        # Not owned (or already deleted): rowcount 0 refuses before any child row.
        conversation_stmt = (
            update(ConversationRecord)
            .where(
                ConversationRecord.conversation_id == conversation_id,
                ConversationRecord.delete_flag == "N",
                ConversationRecord.created_by == user_id,
            )
            .values(update_data)
        )
        conversation_result = session.execute(conversation_stmt)
        if conversation_result.rowcount == 0:
            return False

        from infrastructure.rdb.trajectory.repository import delete_summaries
        delete_summaries(session, [conversation_id], user_id)

        # 2. Mark related messages as deleted
        message_stmt = (
            update(ConversationMessage)
            .where(ConversationMessage.conversation_id == conversation_id, ConversationMessage.delete_flag == "N")
            .values(update_data)
        )
        session.execute(message_stmt)

        # 3. Mark message units as deleted
        unit_stmt = (
            update(ConversationMessageUnit)
            .where(
                ConversationMessageUnit.conversation_id == conversation_id, ConversationMessageUnit.delete_flag == "N"
            )
            .values(update_data)
        )
        session.execute(unit_stmt)

        # 4. Mark search sources as deleted
        search_stmt = (
            update(ConversationSourceSearch)
            .where(
                ConversationSourceSearch.conversation_id == conversation_id,
                ConversationSourceSearch.delete_flag == "N",
            )
            .values(update_data)
        )
        session.execute(search_stmt)

        # 5. Mark image sources as deleted
        image_stmt = (
            update(ConversationSourceImage)
            .where(
                ConversationSourceImage.conversation_id == conversation_id, ConversationSourceImage.delete_flag == "N"
            )
            .values(update_data)
        )
        session.execute(image_stmt)

        # Ownership was already verified in step 1; the cascade only runs
        # after a successful owned-conversation update.
        return True


def delete_conversations_batch(
    conversation_ids: List[int], user_id: Optional[str] = None, *, session: Optional[Session] = None,
) -> List[int]:
    """
    Soft-delete multiple conversations owned by the user (cascading).

    Only conversations whose created_by matches user_id are affected. Child
    rows cascade by conversation_id for the validated set only, so a caller
    passing ids it does not own cannot touch another user's data.

    Args:
        conversation_ids: Conversation IDs to delete
        user_id: Owner filter (created_by) and audit value for updated_by

    Returns:
        List of conversation IDs that were actually deleted
    """
    with (nullcontext(session) if session is not None else get_db_session()) as session:
        ids = [int(i) for i in conversation_ids]
        if not ids:
            return []

        # Ownership boundary: resolve requested ids that belong to the user.
        # Only this set is cascaded below, enforcing tenant isolation.
        owned_rows = session.execute(
            select(ConversationRecord.conversation_id).where(
                ConversationRecord.conversation_id.in_(ids),
                ConversationRecord.created_by == user_id,
                ConversationRecord.delete_flag == 'N'
            ).order_by(asc(ConversationRecord.conversation_id)).with_for_update()
        ).all()
        owned_ids = [row[0] for row in owned_rows]
        if not owned_ids:
            return []

        update_data = {"delete_flag": "Y", "update_time": func.current_timestamp()}
        if user_id:
            update_data = add_update_tracking(update_data, user_id)

        # 1. Mark the owned conversations as deleted
        session.execute(
            update(ConversationRecord)
            .where(ConversationRecord.conversation_id.in_(owned_ids), ConversationRecord.delete_flag == "N")
            .values(update_data)
        )

        from infrastructure.rdb.trajectory.repository import delete_summaries
        delete_summaries(session, owned_ids, user_id)

        # 2. Mark related messages as deleted
        session.execute(
            update(ConversationMessage)
            .where(ConversationMessage.conversation_id.in_(owned_ids), ConversationMessage.delete_flag == "N")
            .values(update_data)
        )

        # 3. Mark message units as deleted
        session.execute(
            update(ConversationMessageUnit)
            .where(ConversationMessageUnit.conversation_id.in_(owned_ids), ConversationMessageUnit.delete_flag == "N")
            .values(update_data)
        )

        # 4. Mark search sources as deleted
        session.execute(
            update(ConversationSourceSearch)
            .where(
                ConversationSourceSearch.conversation_id.in_(owned_ids), ConversationSourceSearch.delete_flag == "N"
            )
            .values(update_data)
        )

        # 5. Mark image sources as deleted
        session.execute(
            update(ConversationSourceImage)
            .where(ConversationSourceImage.conversation_id.in_(owned_ids), ConversationSourceImage.delete_flag == "N")
            .values(update_data)
        )

        return owned_ids


def soft_delete_all_conversations_by_user(user_id: str) -> int:
    """
    Soft-delete all conversations and related records created by a user.

    Returns the number of conversations marked as deleted.
    """
    with get_db_session() as session:
        update_data = {"delete_flag": "Y", "update_time": func.current_timestamp()}

        # 1) Find all conversation ids created by the user
        conv_ids = session.scalars(
            select(ConversationRecord.conversation_id).where(
                ConversationRecord.delete_flag == "N",
                ConversationRecord.created_by == user_id,
            )
        ).all()

        if not conv_ids:
            return 0

        # 2) Mark conversations as deleted
        session.execute(
            update(ConversationRecord)
            .where(ConversationRecord.conversation_id.in_(conv_ids), ConversationRecord.delete_flag == "N")
            .values(update_data)
        )

        from infrastructure.rdb.trajectory.repository import delete_summaries
        delete_summaries(session, conv_ids, user_id)

        # 3) Mark messages as deleted
        session.execute(
            update(ConversationMessage)
            .where(ConversationMessage.conversation_id.in_(conv_ids), ConversationMessage.delete_flag == "N")
            .values(update_data)
        )

        # 4) Mark message units as deleted
        session.execute(
            update(ConversationMessageUnit)
            .where(ConversationMessageUnit.conversation_id.in_(conv_ids), ConversationMessageUnit.delete_flag == "N")
            .values(update_data)
        )

        # 5) Mark search sources as deleted
        session.execute(
            update(ConversationSourceSearch)
            .where(ConversationSourceSearch.conversation_id.in_(conv_ids), ConversationSourceSearch.delete_flag == "N")
            .values(update_data)
        )

        # 6) Mark image sources as deleted
        session.execute(
            update(ConversationSourceImage)
            .where(ConversationSourceImage.conversation_id.in_(conv_ids), ConversationSourceImage.delete_flag == "N")
            .values(update_data)
        )

        return len(conv_ids)


def update_message_opinion(message_id: int, opinion: str, user_id: Optional[str] = None) -> bool:
    """
    Update message like/dislike status

    Args:
        message_id: Message ID (integer)
        opinion: Opinion flag, 'Y' for like, 'N' for dislike, None for no opinion
        user_id: Reserved parameter for updated_by field

    Returns:
        bool: Whether the operation was successful
    """
    with get_db_session() as session:
        # Ensure message_id is of integer type
        message_id = int(message_id)

        # Prepare update data
        update_data = {
            "opinion_flag": opinion,
            # Use the database's CURRENT_TIMESTAMP function
            "update_time": func.current_timestamp(),
        }
        if user_id:
            update_data = add_update_tracking(update_data, user_id)

        # Build the update statement
        stmt = (
            update(ConversationMessage)
            .where(ConversationMessage.message_id == message_id, ConversationMessage.delete_flag == "N")
            .values(update_data)
        )

        # Execute the update statement
        result = session.execute(stmt)

        # Check if any rows were affected
        return result.rowcount > 0


def get_conversation_history(conversation_id: int, user_id: Optional[str] = None) -> Optional[ConversationHistory]:
    """
    Get complete conversation history, including all messages and message units' raw data

    Args:
        conversation_id: Conversation ID (integer)
        user_id: Reserved parameter for created_by and updated_by fields

    Returns:
        Optional[ConversationHistory]: Contains basic conversation information and raw data of all messages and message units
    """
    with get_db_session() as session:
        # Ensure conversation_id is of integer type
        conversation_id = int(conversation_id)

        # First check if conversation exists
        check_stmt = select(
            ConversationRecord.conversation_id,
            ConversationRecord.conversation_title,
            ConversationRecord.agent_id,
            executor_system_key().label("agent_system_key"),
            _optional_conversation_column("target", None),
            ConversationRecord.chat_mode,
            ConversationRecord.knowledge_scope,
            ConversationRecord.runtime_metadata,
            ConversationRecord.runtime_metadata_version,
            _optional_conversation_column("workbench_config", None),
            _optional_conversation_column("workbench_config_version", 0),
            (func.extract("epoch", ConversationRecord.create_time) * 1000).label("create_time"),
            (func.extract("epoch", _activity_time_expression()) * 1000).label("last_activity_time"),
        ).where(ConversationRecord.conversation_id == conversation_id, ConversationRecord.delete_flag == "N")
        if user_id:
            check_stmt = check_stmt.where(ConversationRecord.created_by == user_id)

        conversation = session.execute(check_stmt).first()

        if not conversation:
            return None

        conversation = as_dict(conversation)

        subquery = (
            select(
                func.json_agg(
                    func.json_build_object(
                        "unit_id",
                        ConversationMessageUnit.unit_id,
                        "unit_type",
                        ConversationMessageUnit.unit_type,
                        "unit_content",
                        ConversationMessageUnit.unit_content,
                        "unit_status",
                        ConversationMessageUnit.unit_status,
                        "unit_index",
                        ConversationMessageUnit.unit_index,
                        "tool_call_id",
                        ConversationMessageUnit.tool_call_id,
                        "invocation_id",
                        ConversationMessageUnit.invocation_id,
                    )
                )
            )
            .select_from(ConversationMessageUnit)
            .where(
                ConversationMessageUnit.message_id == ConversationMessage.message_id,
                ConversationMessageUnit.delete_flag == "N",
                ConversationMessageUnit.unit_type.is_not(None),
                ConversationMessageUnit.unit_type != "execution_result",
            )
            .scalar_subquery()
        )

        query = (
            select(
                ConversationMessage.message_id,
                ConversationMessage.message_index,
                ConversationMessage.message_role.label("role"),
                ConversationMessage.message_content,
                ConversationMessage.status,
                ConversationMessage.minio_files,
                ConversationMessage.opinion_flag,
                (func.extract("epoch", ConversationMessage.create_time) * 1000).label("create_time"),
                subquery.label("units"),
            )
            .where(ConversationMessage.conversation_id == conversation_id, ConversationMessage.delete_flag == "N")
            .order_by(
                asc(ConversationMessage.message_index),
                asc(ConversationMessage.message_id),
            )
        )

        message_records = session.execute(query).all()

        # Get search data
        search_stmt = (
            select(ConversationSourceSearch)
            .where(
                ConversationSourceSearch.conversation_id == conversation_id,
                ConversationSourceSearch.delete_flag == "N",
            )
            .order_by(ConversationSourceSearch.search_id)
        )
        search_records = session.scalars(search_stmt).all()

        # Get image data
        image_stmt = select(ConversationSourceImage).where(
            ConversationSourceImage.conversation_id == conversation_id, ConversationSourceImage.delete_flag == "N"
        )
        image_records = session.scalars(image_stmt).all()

        # Integrate message and unit data
        message_list = []
        for record in message_records:
            message_data = as_dict(record)

            if message_data.get("create_time") is not None:
                message_data["create_time"] = int(message_data["create_time"])

            # Ensure units field is empty list instead of None, then sort by unit_index
            if message_data["units"] is None:
                message_data["units"] = []
            else:
                message_data["units"] = sorted(message_data["units"], key=lambda u: u["unit_index"])

            # Process minio_files field - if it's a JSON string, parse it into Python object
            if message_data.get("minio_files"):
                try:
                    if isinstance(message_data["minio_files"], str):
                        message_data["minio_files"] = json.loads(message_data["minio_files"])
                except (json.JSONDecodeError, TypeError):
                    # If parsing fails, keep original value
                    pass

            message_list.append(message_data)

        history = {
            "conversation_id": conversation["conversation_id"],
            "conversation_title": conversation.get("conversation_title"),
            "agent_id": conversation.get("agent_id"),
            "target": conversation.get("target"),
            "agent_system_key": conversation.get("agent_system_key"),
            "chat_mode": conversation.get("chat_mode") or "execution",
            "knowledge_scope": conversation.get("knowledge_scope"),
            "runtime_metadata": strip_reserved_runtime_metadata_fields(conversation.get("runtime_metadata")),
            "runtime_metadata_version": int(conversation.get("runtime_metadata_version") or 0),
            "workbench_config": conversation.get("workbench_config"),
            "workbench_config_version": int(conversation.get("workbench_config_version") or 0),
            "create_time": int(conversation["create_time"]),
            "message_records": message_list,
            "search_records": [as_dict(record) for record in search_records],
            "image_records": [as_dict(record) for record in image_records],
        }
        if conversation.get('workbench_config') is None:
            history['last_activity_time'] = int(
                conversation.get('last_activity_time') or conversation['create_time']
            )
        return history


def _image_exists(session, message_id: int, image_url: str) -> bool:
    stmt = (
        select(ConversationSourceImage)
        .where(
            ConversationSourceImage.message_id == message_id,
            ConversationSourceImage.image_url == image_url,
            ConversationSourceImage.delete_flag == "N",
        )
        .limit(1)
    )
    return session.execute(stmt).scalar_one_or_none() is not None


def create_source_image(image_data: Dict[str, Any], user_id: Optional[str] = None) -> int:
    """
    Create image source reference (skips if the same message_id + image_url already exists).

    Args:
        image_data: Dictionary containing image data, must include the following fields:
            - message_id: Message ID (integer)
            - image_url: Image URL
        user_id: Reserved parameter for created_by and updated_by fields

    Returns:
        int: Newly created image ID (auto-increment ID), or -1 if skipped due to duplicate
    """
    with get_db_session() as session:
        # Ensure message_id is of integer type
        message_id = int(image_data["message_id"])
        image_url = image_data["image_url"]

        # Skip duplicate: same message_id + image_url already in DB
        if _image_exists(session, message_id, image_url):
            return -1

        # Prepare data dictionary
        data = {
            "message_id": message_id,
            "conversation_id": image_data.get("conversation_id"),
            "image_url": image_url,
            "delete_flag": "N",
            # Use the database's CURRENT_TIMESTAMP function
            "create_time": func.current_timestamp(),
        }

        if user_id:
            data = add_creation_tracking(data, user_id)

        # Build the insert statement and return the newly created image ID
        stmt = insert(ConversationSourceImage).values(**data).returning(ConversationSourceImage.image_id)

        # Execute the insert statement
        result = session.execute(stmt)
        image_id = result.scalar_one()

        return image_id


def delete_source_image(image_id: int, user_id: Optional[str] = None) -> bool:
    """
    Delete image source reference (soft delete)

    Args:
        image_id: Image ID (integer)
        user_id: Reserved parameter for updated_by field

    Returns:
        bool: Whether the operation was successful
    """
    with get_db_session() as session:
        # Ensure image_id is an integer
        image_id = int(image_id)

        # Prepare update data
        update_data = {
            "delete_flag": "Y",
            # Use database's CURRENT_TIMESTAMP function
            "update_time": func.current_timestamp(),
        }

        if user_id:
            update_data = add_update_tracking(update_data, user_id)

        # Build the update statement
        stmt = (
            update(ConversationSourceImage)
            .where(ConversationSourceImage.image_id == image_id, ConversationSourceImage.delete_flag == "N")
            .values(update_data)
        )

        # Execute the update statement
        result = session.execute(stmt)

        # Check if any rows were affected
        return result.rowcount > 0


def get_source_images_by_message(message_id: int, user_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """
    Get all associated image source information by message ID

    Args:
        message_id: Message ID
        user_id: Reserved parameter for filtering images created by this user

    Returns:
        List[Dict[str, Any]]: List of image source information
    """
    with get_db_session() as session:
        # Ensure message_id is an integer
        message_id = int(message_id)

        # Build the query using SQLAlchemy's ORM
        stmt = (
            select(ConversationSourceImage)
            .join(ConversationMessage, ConversationSourceImage.message_id == ConversationMessage.message_id)
            .join(ConversationRecord, ConversationMessage.conversation_id == ConversationRecord.conversation_id)
            .where(ConversationSourceImage.message_id == message_id, ConversationSourceImage.delete_flag == "N")
            .order_by(ConversationSourceImage.image_id)
        )

        if user_id:
            stmt = stmt.where(ConversationRecord.created_by == user_id)

        # Execute the query
        image_records = session.scalars(stmt).all()

        # Convert SQLAlchemy model instances to dictionaries
        return [as_dict(record) for record in image_records]


def get_source_images_by_conversation(conversation_id: int, user_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """
    Get all associated image source information by conversation ID

    Args:
        conversation_id: Conversation ID
        user_id: Current user ID, for filtering images created by this user

    Returns:
        List[Dict[str, Any]]: List of image source information
    """
    with get_db_session() as session:
        # Ensure conversation_id is an integer
        conversation_id = int(conversation_id)

        # Build the query
        stmt = (
            select(ConversationSourceImage)
            .join(ConversationRecord, ConversationSourceImage.conversation_id == ConversationRecord.conversation_id)
            .where(
                ConversationSourceImage.conversation_id == conversation_id, ConversationSourceImage.delete_flag == "N"
            )
            .order_by(ConversationSourceImage.image_id)
        )

        if user_id:
            stmt = stmt.where(ConversationRecord.created_by == user_id)

        # Execute the query
        image_records = session.scalars(stmt).all()

        # Convert SQLAlchemy model instances to dictionaries
        return [as_dict(record) for record in image_records]


def create_source_search(search_data: Dict[str, Any], user_id: Optional[str] = None) -> int:
    """
    Create search source reference

    Args:
        search_data: Dictionary containing search data, must include the following fields:
            - message_id: Message ID (integer)
            - source_type: Source type
            - source_title: Source title
            - source_location: Source location/URL
            - source_content: Source content
            - cite_index: Index number
            - search_type: Source tool
            - tool_sign: Source tool simple identifier, used for summary differentiation
            Optional fields:
            - unit_id: Message unit ID (integer)
            - score_overall: Overall relevance score
            - score_accuracy: Accuracy score
            - score_semantic: Semantic relevance score
            - retrieval_highlight_terms: Exact lexical terms returned by retrieval
            - published_date: Publication date
        user_id: Reserved parameter for created_by and updated_by fields

    Returns:
        int: Newly created search ID (auto-increment ID)
    """
    with get_db_session() as session:
        # Ensure message_id is an integer
        message_id = int(search_data["message_id"])

        # Prepare basic data dictionary
        data = {
            "message_id": message_id,
            "conversation_id": search_data.get("conversation_id"),
            "source_type": search_data["source_type"],
            "source_title": search_data["source_title"],
            "source_location": search_data["source_location"],
            "source_content": search_data["source_content"],
            "cite_index": search_data["cite_index"],
            "search_type": search_data["search_type"],
            "tool_sign": search_data["tool_sign"],
            "delete_flag": "N",
            # Use the database's CURRENT_TIMESTAMP function
            "create_time": func.current_timestamp(),
        }

        # Add unit_id if provided
        if "unit_id" in search_data and search_data["unit_id"] is not None:
            data["unit_id"] = int(search_data["unit_id"])

        # Add optional fields
        if "score_overall" in search_data:
            data["score_overall"] = search_data["score_overall"]
        if "score_accuracy" in search_data:
            data["score_accuracy"] = search_data["score_accuracy"]
        if "score_semantic" in search_data:
            data["score_semantic"] = search_data["score_semantic"]
        if "retrieval_highlight_terms" in search_data:
            data["retrieval_highlight_terms"] = search_data["retrieval_highlight_terms"]
        if "published_date" in search_data:
            data["published_date"] = search_data["published_date"]
        if "aidp_metadata" in search_data:
            data["aidp_metadata"] = search_data["aidp_metadata"]
        if "aidp_source_reference" in search_data:
            data["aidp_source_reference"] = search_data["aidp_source_reference"]
        if user_id:
            data = add_creation_tracking(data, user_id)

        # Build the insert statement and return the newly created search ID
        stmt = insert(ConversationSourceSearch).values(**data).returning(ConversationSourceSearch.search_id)

        # Execute the insert statement
        result = session.execute(stmt)
        search_id = result.scalar_one()

        return search_id


def delete_source_search(search_id: int, user_id: Optional[str] = None) -> bool:
    """
    Delete search source reference (soft delete)

    Args:
        search_id: Search ID (integer)
        user_id: Reserved parameter for updated_by field

    Returns:
        bool: Whether the operation was successful
    """
    with get_db_session() as session:
        # Ensure search_id is an integer
        search_id = int(search_id)

        # Prepare update data
        update_data = {
            "delete_flag": "Y",
            # Use the database's CURRENT_TIMESTAMP function
            "update_time": func.current_timestamp(),
        }
        if user_id:
            update_data = add_update_tracking(update_data, user_id)

        # Build the update statement
        stmt = (
            update(ConversationSourceSearch)
            .where(ConversationSourceSearch.search_id == search_id, ConversationSourceSearch.delete_flag == "N")
            .values(update_data)
        )

        # Execute the update statement
        result = session.execute(stmt)

        # Check if any rows were affected
        return result.rowcount > 0


def get_source_searches_by_message(message_id: int, user_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """
    Get all associated search source information by message ID

    Args:
        message_id: Message ID
        user_id: Reserved parameter for created_by and updated_by fields

    Returns:
        List[Dict[str, Any]]: List of search source information
    """
    with get_db_session() as session:
        # Ensure message_id is an integer
        message_id = int(message_id)

        # Build the query
        stmt = (
            select(ConversationSourceSearch)
            .join(ConversationMessage, ConversationSourceSearch.message_id == ConversationMessage.message_id)
            .join(ConversationRecord, ConversationMessage.conversation_id == ConversationRecord.conversation_id)
            .where(ConversationSourceSearch.message_id == message_id, ConversationSourceSearch.delete_flag == "N")
            .order_by(ConversationSourceSearch.search_id)
        )

        if user_id:
            stmt = stmt.where(ConversationRecord.created_by == user_id)

        # Execute the query
        search_records = session.scalars(stmt).all()

        # Convert SQLAlchemy model instances to dictionaries
        return [as_dict(record) for record in search_records]


def get_source_searches_by_conversation(conversation_id: int, user_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """
    Get all associated search source information by conversation ID

    Args:
        conversation_id: Conversation ID
        user_id: Reserved parameter for filtering search content created by this user

    Returns:
        List[Dict[str, Any]]: List of search source information
    """
    with get_db_session() as session:
        # Convert conversation_id to integer
        conversation_id = int(conversation_id)

        # Build the SQL query
        stmt = (
            select(ConversationSourceSearch)
            .join(ConversationRecord, ConversationSourceSearch.conversation_id == ConversationRecord.conversation_id)
            .where(
                ConversationSourceSearch.conversation_id == conversation_id,
                ConversationSourceSearch.delete_flag == "N",
            )
            .order_by(ConversationSourceSearch.search_id)
        )

        if user_id:
            stmt = stmt.where(ConversationRecord.created_by == user_id)

        # Execute the query and get all results
        search_records = session.scalars(stmt).all()

        # Convert SQLAlchemy objects to dictionaries
        return [as_dict(record) for record in search_records]


def get_message(message_id: int, user_id: Optional[str] = None) -> Dict[str, Any]:
    """
    Get message details by message ID

    Args:
        message_id: Message ID
        user_id: Reserved parameter for created_by and updated_by fields

    Returns:
        Dict[str, Any]: Message details
    """
    with get_db_session() as session:
        # Ensure message_id is an integer
        message_id = int(message_id)

        # Build the query
        stmt = (
            select(ConversationMessage)
            .join(ConversationRecord, ConversationMessage.conversation_id == ConversationRecord.conversation_id)
            .where(ConversationMessage.message_id == message_id, ConversationMessage.delete_flag == "N")
        )

        if user_id:
            stmt = stmt.where(ConversationRecord.created_by == user_id)

        # Execute the query and get the first result
        record = session.scalars(stmt).first()

        # Convert the SQLAlchemy object to a dictionary if it exists
        return as_dict(record) if record else None


def get_message_id_by_index(conversation_id: int, message_index: int) -> Optional[int]:
    """
    Get message ID by conversation ID and message index

    Args:
        conversation_id: Conversation ID (integer)
        message_index: Message index (integer)

    Returns:
        Optional[int]: Message ID if found, None otherwise
    """
    with get_db_session() as session:
        # Ensure input parameters are integers
        conversation_id = int(conversation_id)
        message_index = int(message_index)

        # Build the query
        stmt = select(ConversationMessage.message_id).where(
            ConversationMessage.conversation_id == conversation_id,
            ConversationMessage.message_index == message_index,
            ConversationMessage.delete_flag == "N",
        )

        # Execute the query and get the first result
        result = session.execute(stmt).scalar()

        return result


def get_latest_assistant_message_id(conversation_id: int, user_id: Optional[str] = None) -> Optional[int]:
    """
    Get the most recent assistant message ID for a conversation.

    Args:
        conversation_id: Conversation ID (integer)
        user_id: Optional user ID for ownership check

    Returns:
        Optional[int]: The latest assistant message ID, or None if not found
    """
    with get_db_session() as session:
        conversation_id = int(conversation_id)

        stmt = (
            select(ConversationMessage.message_id)
            .where(
                ConversationMessage.conversation_id == conversation_id,
                ConversationMessage.delete_flag == "N",
                ConversationMessage.message_role == "assistant",
            )
            .order_by(desc(ConversationMessage.message_index))
            .limit(1)
        )

        if user_id:
            stmt = stmt.join(
                ConversationRecord, ConversationMessage.conversation_id == ConversationRecord.conversation_id
            ).where(ConversationRecord.created_by == user_id)

        result = session.execute(stmt).scalar()
        return result


def get_latest_user_message_id(conversation_id: int, user_id: str) -> Optional[int]:
    """Return the latest user message in a non-deleted conversation owned by user."""
    with get_db_session() as session:
        stmt = (
            select(ConversationMessage.message_id)
            .join(
                ConversationRecord,
                ConversationMessage.conversation_id == ConversationRecord.conversation_id,
            )
            .where(
                ConversationMessage.conversation_id == int(conversation_id),
                ConversationMessage.message_role == "user",
                ConversationMessage.delete_flag == "N",
                ConversationRecord.created_by == user_id,
                ConversationRecord.delete_flag == "N",
            )
            .order_by(desc(ConversationMessage.message_index))
            .limit(1)
        )
        return session.execute(stmt).scalar()


def get_latest_assistant_message(conversation_id: int, user_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """
    Get the latest assistant message for a conversation, including its status field.
    Used for streaming recovery to check if a stream is still in progress.

    Args:
        conversation_id: Conversation ID
        user_id: Optional user ID for ownership check

    Returns:
        Optional[Dict]: Contains message_id, status, message_content, or None if not found
    """
    with get_db_session() as session:
        conversation_id = int(conversation_id)

        stmt = (
            select(
                ConversationMessage.message_id,
                ConversationMessage.status,
                ConversationMessage.message_content,
            )
            .where(
                ConversationMessage.conversation_id == conversation_id,
                ConversationMessage.delete_flag == "N",
                ConversationMessage.message_role == "assistant",
            )
            .order_by(desc(ConversationMessage.message_index))
            .limit(1)
        )

        if user_id:
            stmt = stmt.join(
                ConversationRecord, ConversationMessage.conversation_id == ConversationRecord.conversation_id
            ).where(ConversationRecord.created_by == user_id)

        result = session.execute(stmt).first()
        if result:
            return {
                "message_id": result.message_id,
                "status": result.status,
                "message_content": result.message_content,
            }
        return None


def get_last_unit_for_message(message_id: int) -> Optional[Dict[str, Any]]:
    """
    Get the last unit (highest unit_index) for a message.
    Used for streaming recovery to determine the resume position.

    Args:
        message_id: Message ID

    Returns:
        Optional[Dict]: Contains unit_id, unit_index, unit_type, unit_content, unit_status,
                        or None if no units exist
    """
    with get_db_session() as session:
        message_id = int(message_id)

        stmt = (
            select(
                ConversationMessageUnit.unit_id,
                ConversationMessageUnit.unit_index,
                ConversationMessageUnit.unit_type,
                ConversationMessageUnit.unit_content,
                ConversationMessageUnit.unit_status,
            )
            .where(ConversationMessageUnit.message_id == message_id, ConversationMessageUnit.delete_flag == "N")
            .order_by(desc(ConversationMessageUnit.unit_index))
            .limit(1)
        )

        result = session.execute(stmt).first()
        if result:
            return {
                "unit_id": result.unit_id,
                "unit_index": result.unit_index,
                "unit_type": result.unit_type,
                "unit_content": result.unit_content,
                "unit_status": result.unit_status,
            }
        return None


def update_message_minio_files(message_id: int, skill_file_uploads: List[Dict[str, Any]]) -> bool:
    """
    Merge skill file uploads into an existing message's minio_files field.

    Args:
        message_id: Message ID to update
        skill_file_uploads: List of skill file upload metadata dicts to append

    Returns:
        bool: True if the message was updated, False if the message was not found
    """
    with get_db_session() as session:
        message_id = int(message_id)

        stmt = select(ConversationMessage).where(
            ConversationMessage.message_id == message_id, ConversationMessage.delete_flag == "N"
        )
        record = session.scalars(stmt).first()
        if not record:
            return False

        existing = record.minio_files
        if existing:
            try:
                if isinstance(existing, str):
                    existing = json.loads(existing)
            except (json.JSONDecodeError, TypeError):
                existing = []
        else:
            existing = []

        existing.extend(skill_file_uploads)
        record.minio_files = json.dumps(existing, ensure_ascii=False)

        return True


def save_history_summary(
    conversation_id: int,
    user_id: str,
    tenant_id: str,
    summary: Dict[str, Any],
    covered_through_message_id: int,
    previous_summary_unit_id: Optional[int] = None,
    trigger: Optional[str] = None,
    history_tokens_before: Optional[int] = None,
    history_tokens_after: Optional[int] = None,
    compaction_attempts: Optional[int] = None,
    compaction_trigger_threshold_tokens: Optional[int] = None,
    compaction_target_tokens: Optional[int] = None,
    *, db_session=None,
) -> int:
    """Persist a validated checkpoint on its last covered assistant message."""
    if not user_id or not tenant_id or not isinstance(summary, dict):
        raise HistorySummaryPersistenceError("user_id, tenant_id and an object summary are required")
    conversation_id = int(conversation_id)
    covered_through_message_id = int(covered_through_message_id)
    if db_session is None:
        user_tenant = _get_user_tenant(user_id)
        if not user_tenant or _get_effective_tenant_id(user_tenant) != tenant_id:
            raise HistorySummaryPersistenceError("conversation is not accessible")
    else:
        from infrastructure.rdb.conversation_state import tenant_membership_matches

        if not tenant_membership_matches(db_session, user_id, tenant_id):
            raise HistorySummaryPersistenceError("conversation is not accessible")

    with (get_db_session() if db_session is None else get_db_session(db_session)) as session:
        owner = session.execute(
            select(ConversationRecord.conversation_id).where(
                ConversationRecord.conversation_id == conversation_id,
                ConversationRecord.created_by == user_id,
                ConversationRecord.delete_flag == "N",
            )
        ).first()
        if not owner:
            raise HistorySummaryPersistenceError("conversation is not accessible")

        covered = session.execute(
            select(
                ConversationMessage.message_id,
                ConversationMessage.message_index,
                ConversationMessage.message_role,
                ConversationMessage.status,
            ).where(
                ConversationMessage.message_id == covered_through_message_id,
                ConversationMessage.conversation_id == conversation_id,
                ConversationMessage.delete_flag == "N",
            )
        ).first()
        if not covered or covered.message_role != "assistant" or covered.status != "completed":
            raise HistorySummaryPersistenceError("coverage must end at a completed assistant message")

        previous_boundary_index = -1
        if previous_summary_unit_id is not None:
            previous = session.execute(
                select(
                    ConversationMessageUnit.unit_content,
                    ConversationMessage.message_index,
                )
                .join(ConversationMessage, ConversationMessage.message_id == ConversationMessageUnit.message_id)
                .where(
                    ConversationMessageUnit.unit_id == int(previous_summary_unit_id),
                    ConversationMessageUnit.conversation_id == conversation_id,
                    ConversationMessageUnit.unit_type == HISTORY_SUMMARY_UNIT_TYPE,
                    ConversationMessageUnit.unit_status == "completed",
                    ConversationMessageUnit.delete_flag == "N",
                    ConversationMessage.delete_flag == "N",
                )
            ).first()
            if not previous or not _parse_history_summary_content(previous.unit_content):
                raise HistorySummaryPersistenceError("previous summary is invalid")
            previous_boundary_index = previous.message_index
            if previous_boundary_index >= covered.message_index:
                raise HistorySummaryPersistenceError("summary coverage must advance")

        incomplete_count = session.scalar(
            select(func.count())
            .select_from(ConversationMessage)
            .where(
                ConversationMessage.conversation_id == conversation_id,
                ConversationMessage.message_index > previous_boundary_index,
                ConversationMessage.message_index <= covered.message_index,
                ConversationMessage.status != "completed",
                ConversationMessage.delete_flag == "N",
            )
        )
        if incomplete_count:
            raise HistorySummaryPersistenceError("history summaries may cover completed messages only")

        max_index = session.scalar(
            select(func.max(ConversationMessageUnit.unit_index)).where(
                ConversationMessageUnit.message_id == covered_through_message_id,
                ConversationMessageUnit.delete_flag == "N",
            )
        )
        payload: Dict[str, Any] = {
            "summary": summary,
            "covered_through_message_id": covered_through_message_id,
        }
        if previous_summary_unit_id is not None:
            payload["previous_summary_unit_id"] = int(previous_summary_unit_id)
        if trigger:
            payload["trigger"] = trigger
        for key, value in {
            "history_tokens_before": history_tokens_before,
            "history_tokens_after": history_tokens_after,
            "compaction_attempts": compaction_attempts,
            "compaction_trigger_threshold_tokens": compaction_trigger_threshold_tokens,
            "compaction_target_tokens": compaction_target_tokens,
        }.items():
            if value is not None:
                payload[key] = int(value)
        row = add_creation_tracking(
            {
                "message_id": covered_through_message_id,
                "conversation_id": conversation_id,
                "unit_index": (max_index if max_index is not None else -1) + 1,
                "unit_type": HISTORY_SUMMARY_UNIT_TYPE,
                "unit_content": json.dumps(payload, ensure_ascii=False),
                "unit_status": "completed",
                "delete_flag": "N",
            },
            user_id,
        )
        return session.execute(
            insert(ConversationMessageUnit).values(**row).returning(ConversationMessageUnit.unit_id)
        ).scalar_one()


_STOPPED_CONTEXT_NOTE = "上一轮已由用户停止，以下内容为已保存的部分结果。"
_UNANSWERED_CONTEXT_NOTE = "该轮未生成有效回复。"
_PARTIAL_CONTEXT_MAX_CHARS = 16000


def _stopped_history_text(message, session, conversation_id: int) -> str:
    """Project saved readable output only; never replay code or infer tool success."""
    body = (message.message_content or "").replace("<user_break>", "").strip()
    if body in {"已停止", "Stopped"}:
        body = ""
    if not body:
        units = session.execute(
            select(
                ConversationMessageUnit.unit_content,
            )
            .where(
                ConversationMessageUnit.conversation_id == conversation_id,
                ConversationMessageUnit.message_id == message.message_id,
                ConversationMessageUnit.unit_type == "execution_logs",
                ConversationMessageUnit.unit_status == "completed",
                ConversationMessageUnit.delete_flag == "N",
            )
            .order_by(desc(ConversationMessageUnit.unit_index))
            .limit(16)
        ).all()
        body = "\n".join(unit.unit_content or "" for unit in reversed(units))
    files = message.minio_files
    if isinstance(files, str):
        try:
            files = json.loads(files)
        except (ValueError, TypeError):
            files = None
    if isinstance(files, list):
        references = [str(item.get("url") or item.get("s3_url") or "") for item in files if isinstance(item, dict)]
        body += "\n" + "\n".join(ref for ref in references if ref)
    body = body.strip()[:_PARTIAL_CONTEXT_MAX_CHARS]
    return _STOPPED_CONTEXT_NOTE + ("\n" + body if body else "")


def _history_turn(user, assistant_text: str, assistant_id=None,
                  annotations=None) -> Dict[str, Any]:
    # Annotations merge into the model-facing user text only; the stored
    # message_content stays clean.
    user_message = user.message_content or ""
    if annotations:
        user_message = format_annotations_for_llm(user_message, annotations)
    return {
        "user_message": user_message,
        "assistant_final_answer": assistant_text,
        "attachments": user.minio_files,
        "user_message_id": user.message_id,
        "assistant_message_id": assistant_id if assistant_id is not None else -user.message_id,
    }


def _is_pre_model_budget_rejection(content: str) -> bool:
    try:
        terminal = json.loads(content)
    except (TypeError, ValueError):
        return False
    if not isinstance(terminal, dict):
        return False
    turn_id = terminal.get("turn_id")
    error = terminal.get("error")
    return (
        terminal.get("schema_version") == 1
        and terminal.get("type") == "run_terminal"
        and terminal.get("runtime_mode") == "native_agent"
        and terminal.get("agent_core") == "jiuwen"
        and terminal.get("status") == "failed"
        and terminal.get("invocation_id") is None
        and isinstance(turn_id, str) and bool(turn_id)
        and isinstance(error, dict)
        and error.get("category") == "JIUWEN_CONTEXT_LIMIT"
        and error.get("request_id") == turn_id
    )


def _pre_model_budget_rejected_ids(session: Session, conversation_id: int, failed_ids: list[int]) -> set[int]:
    if not failed_ids:
        return set()
    units = session.execute(select(
        ConversationMessageUnit.message_id, ConversationMessageUnit.unit_type,
        case((ConversationMessageUnit.unit_type == "run_terminal", ConversationMessageUnit.unit_content))
        .label("terminal_content"), ConversationMessageUnit.invocation_id,
    ).where(
        ConversationMessageUnit.conversation_id == conversation_id,
        ConversationMessageUnit.message_id.in_(failed_ids),
        ConversationMessageUnit.unit_status == "completed",
        ConversationMessageUnit.delete_flag == "N",
        ConversationMessageUnit.unit_type.in_((
            "run_terminal", "step_count", "tool_result", "execution_result", "file_artifact", "subagent_start",
        )),
    )).all()
    root_terminals: dict[int, list[str]] = {}
    execution_ids = set()
    # A prepared model step or resource evidence can predate a later budget rejection in the same run.
    for unit in units:
        if unit.unit_type != "run_terminal" or unit.invocation_id is not None:
            execution_ids.add(unit.message_id)
        else:
            root_terminals.setdefault(unit.message_id, []).append(unit.terminal_content)
    return {
        message_id for message_id, terminals in root_terminals.items()
        if message_id not in execution_ids and len(terminals) == 1 and _is_pre_model_budget_rejection(terminals[0])
    }


def get_historical_context(
    conversation_id: int,
    current_user_message_id: int | None,
    user_id: str,
    tenant_id: str,
    *, before_message_index: int | None = None,
) -> Optional[Dict[str, Any]]:
    """Load authorized completed and stopped turns after the latest valid checkpoint."""
    if not user_id or not tenant_id:
        return None
    user_tenant = _get_user_tenant(user_id)
    if not user_tenant or _get_effective_tenant_id(user_tenant) != tenant_id:
        return None
    conversation_id = int(conversation_id)
    if (current_user_message_id is None) == (before_message_index is None):
        raise ValueError("Historical context requires one message boundary")
    with get_db_session() as session:
        if before_message_index is None:
            current = session.execute(
                select(ConversationMessage.message_id, ConversationMessage.message_index)
                .join(ConversationRecord, ConversationRecord.conversation_id == ConversationMessage.conversation_id)
                .where(
                    ConversationMessage.message_id == int(current_user_message_id),
                    ConversationMessage.conversation_id == conversation_id,
                    ConversationMessage.message_role == "user",
                    ConversationMessage.delete_flag == "N",
                    ConversationRecord.created_by == user_id,
                    ConversationRecord.delete_flag == "N",
                )
            ).first()
            if current is None:
                return None
            before_message_index = current.message_index
        else:
            owned = session.scalar(select(ConversationRecord.conversation_id).where(
                ConversationRecord.conversation_id == conversation_id,
                ConversationRecord.created_by == user_id, ConversationRecord.delete_flag == "N",
            ))
            if owned is None:
                return None

        candidates = session.execute(
            select(
                ConversationMessageUnit.unit_id,
                ConversationMessageUnit.unit_content,
                ConversationMessageUnit.unit_index,
                ConversationMessage.message_index,
            )
            .join(ConversationMessage, ConversationMessage.message_id == ConversationMessageUnit.message_id)
            .where(
                ConversationMessageUnit.conversation_id == conversation_id,
                ConversationMessageUnit.unit_type == HISTORY_SUMMARY_UNIT_TYPE,
                ConversationMessageUnit.unit_status == "completed",
                ConversationMessageUnit.delete_flag == "N",
                ConversationMessage.status == "completed",
                ConversationMessage.delete_flag == "N",
                ConversationMessage.message_index < before_message_index,
            )
            .order_by(desc(ConversationMessage.message_index), desc(ConversationMessageUnit.unit_index))
        ).all()

        summary_record = None
        summary_payload = None
        boundary_index = -1
        for candidate in candidates:
            payload = _parse_history_summary_content(candidate.unit_content)
            if not payload:
                continue
            boundary = session.execute(
                select(
                    ConversationMessage.message_index,
                    ConversationMessage.message_role,
                    ConversationMessage.status,
                ).where(
                    ConversationMessage.message_id == payload["covered_through_message_id"],
                    ConversationMessage.conversation_id == conversation_id,
                    ConversationMessage.delete_flag == "N",
                )
            ).first()
            if (
                boundary
                and boundary.message_role == "assistant"
                and boundary.status == "completed"
                and boundary.message_index == candidate.message_index
                and boundary.message_index < before_message_index
            ):
                summary_record, summary_payload = candidate, payload
                boundary_index = boundary.message_index
                break

        messages = session.execute(
            select(
                ConversationMessage.message_id,
                ConversationMessage.message_index,
                ConversationMessage.message_role,
                ConversationMessage.message_content,
                ConversationMessage.minio_files,
                ConversationMessage.status,
            )
            .where(
                ConversationMessage.conversation_id == conversation_id,
                ConversationMessage.message_index > boundary_index,
                ConversationMessage.message_index < before_message_index,
                or_(ConversationMessage.status.in_(["completed", "stopped"]), and_(
                    ConversationMessage.message_role == "assistant", ConversationMessage.status == "failed",
                )),
                ConversationMessage.delete_flag == "N",
                ConversationMessage.message_role.in_(["user", "assistant"]),
            )
            .order_by(asc(ConversationMessage.message_index), desc(ConversationMessage.message_id))
        ).all()

        rejected_ids = _pre_model_budget_rejected_ids(
            session, conversation_id, [message.message_id for message in messages if message.status == "failed"],
        )
        retained_answer_indices = {
            message.message_index for message in messages
            if message.message_role == "assistant" and message.message_id not in rejected_ids
        }

        # Fetch reply-annotation units for the historical user messages so the
        # model keeps seeing quoted excerpts on later turns while the stored
        # message_content stays clean.
        user_message_ids = [
            message.message_id
            for message in messages
            if message.message_role == "user"
        ]
        annotations_by_message: Dict[int, Any] = {}
        if user_message_ids:
            annotation_rows = session.execute(
                select(
                    ConversationMessageUnit.message_id,
                    ConversationMessageUnit.unit_content,
                ).where(
                    ConversationMessageUnit.conversation_id == conversation_id,
                    ConversationMessageUnit.message_id.in_(user_message_ids),
                    ConversationMessageUnit.unit_type == MESSAGE_ANNOTATIONS_UNIT_TYPE,
                    ConversationMessageUnit.unit_status == "completed",
                    ConversationMessageUnit.delete_flag == "N",
                )
            ).all()
            for row in annotation_rows:
                items = parse_message_annotation_unit(row.unit_content)
                if items is not None:
                    annotations_by_message[int(row.message_id)] = items

        turns: List[Dict[str, Any]] = []
        pending_user = None
        for message in messages:
            if message.message_role == "user":
                if pending_user is not None:
                    turns.append(
                        _history_turn(
                            pending_user,
                            _UNANSWERED_CONTEXT_NOTE,
                            annotations=annotations_by_message.get(pending_user.message_id),
                        )
                    )
                pending_user = message
            elif message.status == "failed":
                # Exclude a pre-model rejection from future prompts while keeping its saved turn visible.
                if (
                    pending_user is not None and message.message_id in rejected_ids
                    and message.message_index == pending_user.message_index + 1
                    and message.message_index not in retained_answer_indices
                ):
                    pending_user = None
            elif pending_user is not None:
                answer = (
                    _stopped_history_text(message, session, conversation_id)
                    if message.status == "stopped"
                    else message.message_content or ""
                )
                turns.append(
                    _history_turn(
                        pending_user,
                        answer,
                        message.message_id,
                        annotations=annotations_by_message.get(pending_user.message_id),
                    )
                )
                pending_user = None
        if pending_user is not None:
            turns.append(
                _history_turn(
                    pending_user,
                    _UNANSWERED_CONTEXT_NOTE,
                    annotations=annotations_by_message.get(pending_user.message_id),
                )
            )

        assistant_ids = [turn["assistant_message_id"] for turn in turns if turn["assistant_message_id"] > 0]
        if assistant_ids:
            records = session.execute(select(
                ConversationMessageUnit.message_id, ConversationMessageUnit.unit_type,
                ConversationMessageUnit.unit_content, ConversationMessageUnit.tool_call_id,
                ConversationMessageUnit.invocation_id, ConversationMessageUnit.unit_index,
            ).where(
                ConversationMessageUnit.conversation_id == conversation_id,
                ConversationMessageUnit.message_id.in_(assistant_ids),
                ConversationMessageUnit.unit_type.in_([
                    "tool", "tool-call", "tool_result", "execution_logs", "error", "file_artifact", "execution_result",
                ]),
                ConversationMessageUnit.unit_status == "completed",
                ConversationMessageUnit.delete_flag == "N",
            ).order_by(asc(ConversationMessageUnit.message_id), asc(ConversationMessageUnit.unit_index))).all()
            by_message = {}
            from nexent.core.agents.context.native_history import decode_history_event

            for record in records:
                history_record = {
                    "record_type": record.unit_type, "content": record.unit_content,
                    "tool_call_id": record.tool_call_id, "invocation_id": record.invocation_id,
                    "unit_index": record.unit_index,
                }
                event = decode_history_event(history_record)
                if event is not None:
                    history_record["execution_event"] = event
                by_message.setdefault(record.message_id, []).append(history_record)
            for turn in turns:
                if turn["assistant_message_id"] in by_message:
                    turn["execution_records"] = by_message[turn["assistant_message_id"]]

        summary_result = None
        if summary_record and summary_payload:
            summary_result = {
                "unit_id": summary_record.unit_id,
                **{key: value for key, value in summary_payload.items()
                   if key not in {"structured_source_proofs", "execution_sources"}},
            }
        return {"history_summary": summary_result, "conversation_turns": turns,
                "current_user_message_index": before_message_index}


def _remove_scope_references(
    scope: Optional[Dict[str, Any]], targets: Dict[str, Set[str]],
) -> Optional[Dict[str, Any]]:
    """Remove selected IDs while preserving an explicitly empty search scope."""
    if scope is None:
        return None
    updated = deepcopy(scope)
    for provider, ids in targets.items():
        key = "knowledge_ids" if provider == "local" else "kds_ids"
        branch = updated[provider]
        kept = [item for item in branch[key] if item not in ids]
        if kept != branch[key]:
            branch[key] = kept
            if not kept:
                branch["mode"] = "disabled"
    return updated


def remove_conversation_knowledge_bindings(
    session: Session, *, index_names: Sequence[str] = (), kds_ids: Sequence[str] = (),
) -> None:
    """Remove deleted IDs from conversation scopes and canonical Workbench config."""
    targets = {}
    if index_names:
        targets["local"] = {
            str(row.knowledge_id) for row in session.query(KnowledgeRecord.knowledge_id).filter(
                KnowledgeRecord.index_name.in_(index_names),
            ).all()
        }
    if kds_ids:
        targets["aidp"] = set(kds_ids)

    filters = []
    for provider, ids in targets.items():
        key = "knowledge_ids" if provider == "local" else "kds_ids"
        for resource_id in sorted(ids):
            selection = {provider: {key: [resource_id]}}
            filters.extend((
                ConversationRecord.knowledge_scope.contains(selection),
                ConversationRecord.workbench_config.contains({"knowledge_scope": selection}),
            ))
    if not filters:
        return

    records = session.query(ConversationRecord).filter(
        ConversationRecord.delete_flag == "N", or_(*filters),
    ).with_for_update().all()
    for record in records:
        scope = _remove_scope_references(record.knowledge_scope, targets)
        workbench = record.workbench_config
        if workbench is not None:
            workbench = {
                **workbench,
                "knowledge_scope": _remove_scope_references(workbench["knowledge_scope"], targets),
            }
        if scope != record.knowledge_scope:
            record.knowledge_scope = scope
        if workbench != record.workbench_config:
            record.workbench_config = workbench
            record.workbench_config_version += 1
        record.update_time = func.current_timestamp()


def retain_creator_histories(user_id, executor_id, target, *, session=None):
    """Keep the latest three owned Agent or Skill creator conversations and cascade soft deletion."""
    if not user_id or not executor_id or not target or target.get("type") not in ("agent", "skill"):
        return
    with (nullcontext(session) if session is not None else get_db_session()) as session:
        _lock_conversation_limit_scope(session, f"creator-history:{user_id}:{executor_id}:{target['type']}:{target['id']}")
        excess = session.scalars(
            select(ConversationRecord.conversation_id).where(
                ConversationRecord.created_by == user_id,
                ConversationRecord.agent_id == executor_id,
                ConversationRecord.target == target,
                ConversationRecord.delete_flag == "N",
            ).order_by(_activity_time_expression().desc(), ConversationRecord.conversation_id.desc()).offset(3)
        ).all()
        if excess:
            delete_conversations_batch(excess, user_id, session=session)


def bind_creation_conversation_target(conversation_id, executor_id, expected_target, target, user_id):
    """Compare-and-set a resource target without changing the executor or messages."""
    with get_db_session() as session:
        if target.get("type") in ("agent", "skill"):
            _lock_conversation_limit_scope(session, f"creator-history:{user_id}:{executor_id}:{target['type']}:{target['id']}")
        predicate = ConversationRecord.target.is_(None) if expected_target is None else ConversationRecord.target == expected_target
        update_data = {"target": target, "updated_by": user_id}
        if target.get("type") in ("agent", "skill"):
            update_data.update(update_time=func.current_timestamp(),
                               last_activity_time=func.timezone("UTC", func.clock_timestamp()))
        result = session.execute(update(ConversationRecord).where(
            ConversationRecord.conversation_id == conversation_id,
            ConversationRecord.created_by == user_id,
            ConversationRecord.agent_id == executor_id,
            ConversationRecord.delete_flag == "N", predicate,
        ).values(**update_data))
        bound = result.rowcount == 1
        if bound:
            retain_creator_histories(user_id, executor_id, target, session=session)
        return bound
