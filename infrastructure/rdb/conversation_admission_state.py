# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Shared storage operations for a staged conversation turn."""

from contracts.conversation.messages import NO_ASSISTANT_MESSAGE
import json
from copy import deepcopy
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone

from sqlalchemy import func, or_, select, update

from agentos.protocol import AgentRunReference
from contracts.agent.automation import AutomationProposalStatus
from contracts.constants.environment import ENABLE_AGENT_WORKBENCH
from contracts.conversation.messages import MessageSource
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import (
    AppException, AutomationNotFoundError, ConversationNotFoundError, FirstTurnPendingError, RuntimeMetadataVersionConflict,
    WorkbenchConfigVersionConflict, WorkbenchError,
)
from agentos.runtime_metadata import strip_reserved_runtime_metadata_fields
from infrastructure.rdb.agent_admission import AdmissionScopeError, ConversationRunAdmission
from infrastructure.rdb.automation_proposal import AgentAutomationProposal
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.conversation_message_write import (
    assert_workbench_topology, insert_conversation_message, lock_conversation_limit_scope,
)
from infrastructure.rdb.conversation_projection_receipt import ConversationProjectionReceipt
from infrastructure.rdb.conversation_record import ConversationMessage, ConversationMessageUnit, ConversationRecord
from infrastructure.workbench_credentials import public_workbench_config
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
    source_user_message_id: int | None = None
    metrics_started_ns: int | None = None


@dataclass(frozen=True)
class LegacyResumeReceipt:
    run_id: str
    assistant_message_id: int
    status: str


@dataclass(frozen=True)
class LegacyTerminalMessage:
    assistant_message_id: int
    status: str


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


def first_turn_pending(conversation_id: int):
    """SQL predicate for an owned conversation between the first receipt and confirmation."""
    admission = ConversationRunAdmission
    return select(1).where(
        admission.conversation_id == conversation_id,
        admission.delete_flag == "N",
        or_(
            admission.status.in_(("first_queued", "first_preparing")),
            (admission.status == "dispatching") & admission.prepared_user_turn["first_submission"].as_boolean().is_(True),
        ),
    ).exists()


def require_configuration_ready(session, conversation_id: int) -> None:
    """Check after locking the conversation. Staging locks the admission first, so never lock it here."""
    if session.scalar(select(first_turn_pending(conversation_id))) is True:
        raise FirstTurnPendingError()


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
    *, failure_status: str | None = None, only_unconfirmed: bool = False, error_code: str | None = None,
) -> bool:
    """Close the locked turn once and report whether its original consent is still active."""
    conversation_id = reference.conversation_id
    row = session.scalar(pending_prepared_turn(*prepared_turn_scope(reference, user_id, tenant_id)).with_for_update())
    if row is None or (only_unconfirmed and row.prepared_assistant_id is not None):
        return False
    if row.prepared_assistant_id is None:
        row.status = "rejected"
        row.journal_available = False
        if conversation is not None and (row.prepared_user_turn or {}).get("first_submission"):
            insert_conversation_message(session, {
                "conversation_id": conversation_id, "message_idx": row.prepared_message_index,
                "role": "assistant", "content": "",
            }, user_id, status=failure_status or "failed")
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
            "source_user_message_id", "memory_turn_time",
        ) if key in memory_context
    } if (row.prepared_assistant_id is not None
          and ("memory_turn_time" in memory_context or (
              "omitted_user_query" in memory_context and memory_context.get("memory_agent_id") is not None
          ))) else None
    if row.status == "rejected" and memory_context.get("first_submission"):
        # Staging committed model and knowledge choices. Runtime metadata requires admission.
        row.prepared_user_turn = {
            "first_user_message_id": memory_context.get("source_user_message_id"),
            "configuration_saved": True,
            **({"first_error_code": error_code} if error_code is not None else {}),
        }
    row.prepared_automation_context = None
    row.prepared_message_index = None
    return (
        failure_status is None and row.prepared_assistant_id is not None and row.evolution_enabled_at_admission
        and conversation is not None and conversation.online_evolution_enabled
        and row.evolution_epoch == conversation.online_evolution_epoch
    )


def reject_unconfirmed_turn(reference: AgentRunReference, user_id: str, tenant_id: str, *, error_code: str | None = None) -> None:
    """Release an owned staging record that Runtime definitively refused to admit."""
    with get_db_session() as session:
        if not tenant_membership_matches(session, user_id, tenant_id):
            raise AdmissionScopeError
        conversation = owned_conversation(session, reference.conversation_id, user_id, lock=True)
        if conversation is None:
            raise AdmissionScopeError
        close_prepared_turn(session, conversation, reference, user_id, tenant_id,
                            only_unconfirmed=True, error_code=error_code)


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
        (row.prepared_user_turn or {}).get("source_user_message_id"),
        (row.prepared_user_turn or {}).get("metrics_started_ns"),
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


class PreparedTurnConflict(ValueError):
    """The conversation changed before the prepared turn could be accepted."""


@dataclass(frozen=True)
class SavedUserTurn:
    message_id: int
    message_index: int
    message_source: str
    memory_turn_time: datetime | None = field(default=None, compare=False)


def saved_user_message(session, conversation_id, user_id, message_index, query, files):
    message = ConversationMessage
    row = session.scalar(select(message).where(
        message.conversation_id == conversation_id, message.created_by == user_id,
        message.message_index == message_index, message.message_role == "user",
        message.status == "completed", message.delete_flag == "N",
    ).order_by(message.message_id.desc()).limit(1))
    if row is None or message_index < 0 or message_index % 2 or row.message_content != query:
        raise PreparedTurnConflict
    try:
        attachments = json.loads(row.minio_files) if row.minio_files else []
    except (ValueError, TypeError) as exc:
        raise PreparedTurnConflict from exc
    if (attachments or []) != (files or []) or row.message_source not in {"CHAT", "AUTOMATION"}:
        raise PreparedTurnConflict
    return SavedUserTurn(row.message_id, row.message_index, row.message_source)


def resolve_conversation_retry_user(session, conversation_id, user_id, message_id, message_index, content, minio_files):
    """Authorize a retry boundary without appending another user turn."""
    def file_keys(value):
        if isinstance(value, str):
            value = json.loads(value)
        return [item.get("object_name") or item.get("url") or item.get("name")
                if isinstance(item, dict) else item for item in (value or [])]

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


def _retry_user_turn(session, conversation_id, user_id, message_id, message_index, query, files):
    resolved_id, resolved_index = resolve_conversation_retry_user(
        session, conversation_id, user_id, message_id, message_index, query, files,
    )
    message = session.get(ConversationMessage, resolved_id)
    turn_time = message.create_time.replace(tzinfo=timezone.utc, microsecond=0) if message.create_time else None
    return SavedUserTurn(resolved_id, resolved_index, message.message_source or MessageSource.CHAT, turn_time)


def read_retry_user_turn(conversation_id, user_id, tenant_id, message_id, message_index, query, files) -> SavedUserTurn:
    """Resolve an explicit public retry target within the caller's tenant."""
    with get_db_session() as session:
        if not tenant_membership_matches(session, user_id, tenant_id):
            raise AdmissionScopeError
        lock_conversation_limit_scope(session, f"conversation-turn-limit:{conversation_id}")
        if owned_conversation(session, conversation_id, user_id) is None:
            raise AdmissionScopeError
        source = _retry_user_turn(session, conversation_id, user_id, message_id, message_index, query, files)
        admission = ConversationRunAdmission
        context = admission.prepared_user_turn
        time_value = context["memory_turn_time"].as_string()
        source_id = context["source_user_message_id"].as_integer()
        assistant = ConversationMessage
        # Older projections kept the clock but cleared the source ID when closing.
        legacy_reply = select(assistant.message_id).where(
            assistant.message_id == admission.prepared_assistant_id, assistant.message_id > source.message_id,
            assistant.conversation_id == conversation_id, assistant.created_by == user_id,
            assistant.message_index == source.message_index + 1, assistant.message_role == "assistant",
            assistant.message_source == source.message_source,
        ).exists()
        original_time = session.scalar(select(time_value).where(
            admission.conversation_id == conversation_id, admission.created_by == user_id,
            admission.tenant_id == tenant_id, admission.status == "admitted", admission.delete_flag == "N",
            or_(source_id == source.message_id, source_id.is_(None) & legacy_reply), time_value.is_not(None),
        ).order_by(admission.create_time, admission.scope_sha256).limit(1))
        if original_time:
            try:
                turn_time = datetime.fromisoformat(original_time)
            except (TypeError, ValueError):
                return source
            if turn_time.tzinfo is not None:
                return replace(source, memory_turn_time=turn_time)
        return source


def require_retry_user(session, conversation_id, user_id, source, user_turn):
    try:
        current = _retry_user_turn(
            session, conversation_id, user_id, source.message_id, source.message_index,
            user_turn["query"], user_turn["minio_files"],
        )
    except AppException as exc:
        if exc.error_code != ErrorCode.COMMON_VALIDATION_ERROR:
            raise
        raise PreparedTurnConflict from exc
    if current != source:
        raise PreparedTurnConflict


def require_saved_head(session, conversation_id, user_id, source, user_turn):
    current = saved_user_message(
        session, conversation_id, user_id, source.message_index, user_turn["query"], user_turn["minio_files"],
    )
    message = ConversationMessage
    head = session.scalar(select(message.message_id).where(
        message.conversation_id == conversation_id, message.delete_flag == "N",
    ).order_by(message.message_index.desc(), message.message_id.desc()).limit(1))
    if current != source or head != source.message_id:
        raise PreparedTurnConflict


def require_metadata_version(conversation: ConversationRecord, expected: int) -> None:
    current = conversation.runtime_metadata_version or 0
    if current != expected:
        raise RuntimeMetadataVersionConflict(current)


def require_workbench_version(conversation: ConversationRecord, expected: int, config: dict) -> None:
    current = conversation.workbench_config_version or 0
    if current != expected:
        raise WorkbenchConfigVersionConflict(current, public_workbench_config(conversation.workbench_config))
    assert_workbench_topology(conversation, config)


def confirm_turn_in_session(session, conversation, turn: PreparedTurn) -> PreparedTurn | None:
    """Commit an admitted turn using the caller's conversation and quota locks."""
    conversation_id = turn.reference.conversation_id
    row = session.scalar(select(ConversationRunAdmission).where(*prepared_turn_scope(turn.reference, turn.user_id, turn.tenant_id)).with_for_update())
    if row is None or (row.prepared_assistant_id is None and row.prepared_message_index is None):
        return None
    if row.prepared_message_index is None:
        return prepared_turn_view(row, session, message_index=turn.message_index)
    if row.prepared_assistant_id is None:
        user_turn = row.prepared_user_turn
        source_message_id = user_turn.get("source_user_message_id")
        omitted_user = user_turn.get("omitted_user") is True
        if omitted_user and user_turn.get("background_run") is True:
            if user_turn.get("new_conversation") or source_message_id is not None:
                raise PreparedTurnConflict
        elif omitted_user:
            if (not user_turn.get("new_conversation") or source_message_id is not None
                    or session.scalar(select(ConversationMessage.message_id).where(
                        ConversationMessage.conversation_id == conversation_id,
                        ConversationMessage.delete_flag == "N",
                    ).limit(1)) is not None):
                raise PreparedTurnConflict
        elif source_message_id is None:
            if next_message_index_in_session(session, conversation_id) != row.prepared_message_index - 1:
                raise PreparedTurnConflict
        else:
            validate_source = require_retry_user if user_turn.get("retry_user") else require_saved_head
            validate_source(session, conversation_id, turn.user_id, SavedUserTurn(
                source_message_id, row.prepared_message_index - 1, user_turn["source_user_message_source"],
            ), user_turn)
        workbench = user_turn.get("workbench_update")
        knowledge = user_turn.get("knowledge_update")
        metadata_update = user_turn.get("metadata_update")
        if knowledge is not None:
            expected = knowledge["value"] if user_turn["new_conversation"] else knowledge["expected"]
            if conversation.knowledge_scope != expected:
                raise PreparedTurnConflict
        if workbench is not None:
            config = workbench["config"]
            config_version = workbench["version"] if user_turn["new_conversation"] else workbench["expected_version"]
            require_workbench_version(conversation, config_version, config)
        if metadata_update is not None:
            metadata_version = metadata_update["expected_version"]
            require_metadata_version(conversation, metadata_version)

        if workbench is not None and (config != conversation.workbench_config or metadata_update is not None):
            conversation.workbench_config = config
            conversation.workbench_config_version = workbench["version"]
            conversation.knowledge_scope = config.get("knowledge_scope")
            conversation.updated_by = turn.user_id
            conversation.update_time = func.now()
        if knowledge is not None and conversation.knowledge_scope != knowledge["value"]:
            conversation.knowledge_scope = knowledge["value"]
            conversation.updated_by = turn.user_id
            conversation.update_time = func.now()
        if metadata_update is not None:
            conversation.runtime_metadata = strip_reserved_runtime_metadata_fields(metadata_update["value"])
            conversation.runtime_metadata_version = metadata_version + 1
            conversation.updated_by = turn.user_id
            conversation.update_time = func.now()
        user_message = {
            "conversation_id": conversation_id, "message_idx": row.prepared_message_index - 1,
            "role": "user", "content": user_turn["query"], "minio_files": user_turn["minio_files"],
        }
        if user_turn.get("annotations") is not None:
            user_message["annotations"] = user_turn["annotations"]
        clarification = user_turn.get("clarification_response")
        options = {}
        if clarification is not None and source_message_id is None:
            user_message["clarification_response"] = clarification
            options["expected_clarification_source_id"] = user_turn["clarification_source_id"]
        try:
            if source_message_id is None and not omitted_user:
                source_message_id = insert_conversation_message(session, user_message, turn.user_id, **options)
        except AppException as exc:
            if clarification is None or exc.error_code != ErrorCode.COMMON_VALIDATION_ERROR:
                raise
            raise PreparedTurnConflict from exc
        source_options = {"message_source": MessageSource(user_turn["source_user_message_source"])} if (
            "source_user_message_source" in user_turn
        ) else {}
        row.prepared_assistant_id = insert_conversation_message(session, {
            "conversation_id": conversation_id, "message_idx": row.prepared_message_index,
            "role": "assistant", "content": "",
            "source_run_id": row.run_id, "source_user_message_id": source_message_id,
        }, turn.user_id, status="streaming", streaming_owner="management", **source_options)
        conversation.chat_mode = user_turn["chat_mode"]
        if workbench is None:
            conversation.agent_id = user_turn["agent_id"]
        row.prepared_user_turn = {
            key: user_turn[key]
            for key in ("memory_agent_id", "workbench_skill_root", "source_user_message_source",
                        "background_run", "first_opening_events", "metrics_started_ns", "memory_turn_time")
            if key in user_turn
        } or None
        if source_message_id is not None:
            row.prepared_user_turn = {**(row.prepared_user_turn or {}), "source_user_message_id": source_message_id}
        if omitted_user and user_turn.get("memory_agent_id") is not None:
            row.prepared_user_turn = {**(row.prepared_user_turn or {}), "omitted_user_query": user_turn["query"]}
        if row.prepared_automation_context is not None:
            row.prepared_automation_context = {
                **row.prepared_automation_context, "source_message_id": source_message_id,
            }
        row.status = "admitted"
        row.journal_available = True
    return prepared_turn_view(row, session)


def confirm_admitted_turn(reference: AgentRunReference, user_id: str, tenant_id: str) -> PreparedTurn | None:
    """Look up and confirm the exact staging record in a single transaction."""
    with get_db_session() as session:
        lock_conversation_limit_scope(session, f"conversation-turn-limit:{reference.conversation_id}")
        if not tenant_membership_matches(session, user_id, tenant_id):
            raise AdmissionScopeError
        conversation = owned_conversation(session, reference.conversation_id, user_id, lock=True)
        if conversation is None:
            raise AdmissionScopeError
        row = session.scalar(pending_prepared_turn(*prepared_turn_scope(reference, user_id, tenant_id)))
        if row is None:
            return None
        return confirm_turn_in_session(session, conversation, prepared_turn_view(row, session))


def read_prepared_turn(reference: AgentRunReference, user_id: str, tenant_id: str) -> PreparedTurn | None:
    with get_db_session() as session:
        if (not tenant_membership_matches(session, user_id, tenant_id)
                or owned_conversation(session, reference.conversation_id, user_id) is None):
            raise AdmissionScopeError
        row = session.scalar(pending_prepared_turn(*prepared_turn_scope(reference, user_id, tenant_id)))
        return prepared_turn_view(row, session) if row is not None else None


def read_pending_turn(conversation_id: int, user_id: str, tenant_id: str) -> PreparedTurn | None:
    with get_db_session() as session:
        if (not tenant_membership_matches(session, user_id, tenant_id)
                or owned_conversation(session, conversation_id, user_id) is None):
            raise AdmissionScopeError
        row = pending_for_conversation(session, conversation_id, user_id, tenant_id)
        return prepared_turn_view(row, session) if row is not None else None


def close_turn(turn: PreparedTurn, *, failure_status: str | None = None) -> bool:
    with get_db_session() as session:
        conversation = None
        if tenant_membership_matches(session, turn.user_id, turn.tenant_id):
            conversation = owned_conversation(session, turn.reference.conversation_id, turn.user_id, lock=True)
        return close_prepared_turn(
            session, conversation, turn.reference, turn.user_id, turn.tenant_id, failure_status=failure_status,
        )


def pending_turns(after_run_id: str, limit: int) -> list[PreparedTurn]:
    admission = ConversationRunAdmission
    with get_db_session() as session:
        rows = session.scalars(pending_prepared_turn(admission.run_id > after_run_id).order_by(admission.run_id).limit(limit))
        return [prepared_turn_view(row, session) for row in rows]



def _owned_automation_conversation(session, conversation_id, user_id, tenant_id) -> bool:
    return tenant_membership_matches(session, user_id, tenant_id) and (
        owned_conversation(session, conversation_id, user_id) is not None
    )


def automation_turn(reference: AgentRunReference, user_id: str, tenant_id: str) -> PreparedTurn | None:
    admission = ConversationRunAdmission
    with get_db_session() as session:
        if not _owned_automation_conversation(session, reference.conversation_id, user_id, tenant_id):
            return None
        row = session.scalar(pending_prepared_turn(
            admission.run_id == reference.run_id, admission.conversation_id == reference.conversation_id,
            admission.created_by == user_id, admission.tenant_id == tenant_id,
            admission.prepared_automation_context.is_not(None),
        ))
        return prepared_turn_view(row, session) if row is not None else None


def automation_source(turn: PreparedTurn) -> dict | None:
    with get_db_session() as session:
        if not _owned_automation_conversation(session, turn.reference.conversation_id, turn.user_id, turn.tenant_id):
            return None
        row = session.scalar(pending_prepared_turn(*prepared_turn_scope(turn.reference, turn.user_id, turn.tenant_id)))
        if row is None or row.status != "admitted" or not row.prepared_automation_context:
            return None
        context = row.prepared_automation_context
        message = session.scalar(select(ConversationMessage).where(
            ConversationMessage.message_id == context["source_message_id"],
            ConversationMessage.conversation_id == turn.reference.conversation_id,
            ConversationMessage.created_by == turn.user_id, ConversationMessage.message_role == "user",
            ConversationMessage.message_index == row.prepared_message_index - 1,
            ConversationMessage.status == "completed", ConversationMessage.delete_flag == "N",
        ))
        return {**context, "user_message": message.message_content} if message is not None else None


def previous_automation_invitation(
    conversation_id: int, tenant_id: str, user_id: str, before_index: int,
) -> int | None:
    """Resolve a proposal from its server-linked card on the immediately preceding turn."""
    message, unit, proposal = ConversationMessage, ConversationMessageUnit, AgentAutomationProposal
    previous = select(message.message_id).where(
        message.conversation_id == conversation_id, message.created_by == user_id,
        message.message_index == before_index - 1, message.delete_flag == "N",
    ).order_by(message.message_id.desc()).limit(1).scalar_subquery()
    with get_db_session() as session:
        cards = session.execute(
            select(unit.unit_id, unit.unit_content, message.message_id)
            .join(message, message.message_id == unit.message_id)
            .where(
                message.message_id == previous, message.message_role == "assistant",
                message.status == "completed", unit.conversation_id == conversation_id,
                unit.created_by == user_id, unit.delete_flag == "N", unit.unit_status == "completed",
                unit.unit_type == "automation_proposal",
            )
            .limit(2)
        ).all()
        if len(cards) != 1:
            return None
        unit_id, content, message_id = cards[0]
        try:
            card = json.loads(content)
        except (TypeError, ValueError):
            return None
        if not isinstance(card, dict) or card.get("executable") is not True or card.get("confirmed_task_id"):
            return None
        proposal_id = card.get("proposal_id")
        if type(proposal_id) is not int or not 0 < proposal_id < 2 ** 63:
            return None
        source = select(message.message_id).where(
            message.conversation_id == conversation_id, message.created_by == user_id,
            message.message_index == before_index - 2, message.message_role == "user",
            message.status == "completed", message.delete_flag == "N",
        ).order_by(message.message_id.desc()).limit(1).scalar_subquery()
        link = session.scalar(select(proposal.proposed_task).where(
            proposal.proposal_id == proposal_id, proposal.conversation_id == conversation_id,
            proposal.tenant_id == tenant_id, proposal.user_id == user_id, proposal.delete_flag == "N",
            proposal.status == AutomationProposalStatus.PENDING.value, proposal.expires_at > func.now(),
            or_(proposal.source_message_id.is_(None), proposal.source_message_id == source),
        ))
        if not isinstance(link, dict):
            return None
        if (link.get("_conversation_message_id"), link.get("_conversation_unit_id")) != (message_id, unit_id):
            return None
        return proposal_id


def read_automation_conversation(conversation_id: int, tenant_id: str, user_id: str) -> dict | None:
    """Read the saved Workbench state only for the actor's own conversation."""
    with get_db_session() as session:
        if not tenant_membership_matches(session, user_id, tenant_id):
            return None
        conversation = owned_conversation(session, conversation_id, user_id)
        if conversation is None:
            return None
        return {
            "selected_model_id": conversation.selected_model_id,
            "workbench_config": conversation.workbench_config,
            "workbench_config_version": conversation.workbench_config_version,
        }


def associate_automation_proposal_conversation(conversation_id: int, agent_id: int, tenant_id: str, user_id: str) -> int:
    """Apply the same latest Agent association for a proposal from an admitted chat turn."""
    with get_db_session() as session:
        conversation = None
        if tenant_membership_matches(session, user_id, tenant_id):
            conversation = owned_conversation(session, conversation_id, user_id, lock=True)
        if conversation is None:
            raise AutomationNotFoundError("Conversation does not exist or is not accessible.")
        conversation.agent_id = agent_id
        conversation.updated_by = user_id
        conversation.update_time = func.now()
        return conversation.conversation_id


def write_confirmed_automation_card(proposal: dict, payload: dict, user_id: str) -> None:
    """Update only the owned card that the confirmed proposal references."""
    task = proposal["proposed_task"]
    unit_id = task.get("_conversation_unit_id")
    message_id = task.get("_conversation_message_id")
    if not unit_id or not message_id:
        return
    unit = ConversationMessageUnit
    with get_db_session() as session:
        if not _owned_automation_conversation(session, proposal["conversation_id"], user_id, proposal["tenant_id"]):
            return
        session.execute(update(unit).where(
            unit.unit_id == unit_id, unit.message_id == message_id,
            unit.conversation_id == proposal["conversation_id"], unit.created_by == user_id,
            unit.delete_flag == "N", unit.unit_type == "automation_proposal", unit.unit_status == "completed",
        ).values(unit_content=json.dumps(payload, ensure_ascii=False), updated_by=user_id, update_time=func.now()))
