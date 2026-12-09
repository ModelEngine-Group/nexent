# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Management-owned public conversation admission and projection markers."""


from contracts.agent import WorkbenchSessionConfig
from contracts.agentos import AgentRunReference, WorkbenchSkillLookup
from contracts.constants.environment import ENABLE_AGENT_WORKBENCH
from contracts.errors.exceptions import WorkbenchError
from management.db.conversation.repository import (
    _lock_conversation_limit_scope,
    create_conversation,
)
from sqlalchemy import select

from infrastructure.rdb.agent_admission import (
    AdmissionScopeError,
    ConversationRunAdmission,
)
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.conversation_admission_state import (
    NO_ASSISTANT_MESSAGE as NO_ASSISTANT_MESSAGE,
)
from infrastructure.rdb.conversation_admission_state import (
    LegacyResumeReceipt as LegacyResumeReceipt,
)
from infrastructure.rdb.conversation_admission_state import (
    LegacyTerminalMessage as LegacyTerminalMessage,
)
from infrastructure.rdb.conversation_admission_state import (
    PreparedTurn as PreparedTurn,
)
from infrastructure.rdb.conversation_admission_state import (
    PreparedTurnConflict as PreparedTurnConflict,
)
from infrastructure.rdb.conversation_admission_state import (
    SavedUserTurn as SavedUserTurn,
)
from infrastructure.rdb.conversation_admission_state import (
    automation_source as automation_source,
)
from infrastructure.rdb.conversation_admission_state import (
    automation_turn as automation_turn,
)
from infrastructure.rdb.conversation_admission_state import (
    close_prepared_turn,
    confirm_turn_in_session,
    cursorless_resume_in_session,
    legacy_resume_index_in_session,
    owned_conversation,
    prepared_turn_scope,
)
from infrastructure.rdb.conversation_admission_state import (
    next_message_index_in_session as _next_index,
)
from infrastructure.rdb.conversation_admission_state import (
    pending_for_conversation as _pending_for_conversation,
)
from infrastructure.rdb.conversation_admission_state import (
    pending_prepared_turn as _pending,
)
from infrastructure.rdb.conversation_admission_state import (
    prepared_turn_view as _view,
)
from infrastructure.rdb.conversation_admission_state import (
    read_retry_user_turn as read_retry_user_turn,
)
from infrastructure.rdb.conversation_admission_state import (
    previous_automation_invitation as previous_automation_invitation,
)
from infrastructure.rdb.conversation_admission_state import (
    saved_user_message as _saved_user_message,
)
from infrastructure.rdb.conversation_record import (
    ConversationMessage,
    ConversationRecord,
)
from infrastructure.rdb.conversation_staging import stage_turn as _stage_turn
from infrastructure.rdb.conversation_state import tenant_membership_matches
from infrastructure.rdb.workbench_mounts import read_automation_workbench_mounts
from infrastructure.workbench_credentials import conversation_mount_scope, open_workbench_config


def _owned(session, conversation_id, user_id, tenant_id, *, lock=False):
    if not tenant_membership_matches(session, user_id, tenant_id):
        return None
    return owned_conversation(session, conversation_id, user_id, lock=lock)


def _turn_scope(turn):
    return prepared_turn_scope(turn.reference, turn.user_id, turn.tenant_id)


def allocate_conversation_id() -> int:
    """Reserve a sequence value without exposing a conversation before compilation."""
    sequence = ConversationRecord.__table__.c.conversation_id.default
    with get_db_session() as session:
        return session.scalar(select(sequence.next_value()))


def next_message_index(conversation_id: int, user_id: str, tenant_id: str) -> int:
    with get_db_session() as session:
        if _owned(session, conversation_id, user_id, tenant_id) is None:
            raise AdmissionScopeError
        return _next_index(session, conversation_id)


def read_saved_user_turn(conversation_id, user_id, tenant_id, message_index, query, files) -> SavedUserTurn:
    """Find the source of an old signed request, including an already answered retry."""
    with get_db_session() as session:
        if _owned(session, conversation_id, user_id, tenant_id) is None:
            raise AdmissionScopeError
        return _saved_user_message(session, conversation_id, user_id, message_index, query, files)


def read_saved_user_turn_by_id(conversation_id, user_id, tenant_id, message_id, query, files) -> SavedUserTurn:
    """Pin the recorded automation source even when historical message indexes have gaps."""
    message = ConversationMessage
    with get_db_session() as session:
        if _owned(session, conversation_id, user_id, tenant_id) is None:
            raise AdmissionScopeError
        index = session.scalar(select(message.message_index).where(
            message.conversation_id == conversation_id, message.message_id == message_id,
            message.created_by == user_id, message.delete_flag == "N",
        ))
        if index is None:
            raise PreparedTurnConflict
        current = _saved_user_message(session, conversation_id, user_id, index, query, files)
        if current.message_id != message_id:
            raise PreparedTurnConflict
        return current


def read_saved_user_turn_head(conversation_id, user_id, tenant_id, query, files) -> SavedUserTurn:
    """Identify an already-saved source without inferring its index from history length."""
    with get_db_session() as session:
        if _owned(session, conversation_id, user_id, tenant_id, lock=True) is None:
            raise AdmissionScopeError
        message = ConversationMessage
        head = session.scalar(select(message).where(
            message.conversation_id == conversation_id, message.delete_flag == "N",
        ).order_by(message.message_index.desc().nulls_first(), message.message_id.desc()).limit(1))
        if head is None or type(head.message_index) is not int:
            raise PreparedTurnConflict
        source = _saved_user_message(session, conversation_id, user_id, head.message_index, query, files)
        if source.message_id != head.message_id:
            raise PreparedTurnConflict
        return source


def pending_turn(conversation_id: int, user_id: str, tenant_id: str) -> PreparedTurn | None:
    with get_db_session() as session:
        if _owned(session, conversation_id, user_id, tenant_id) is None:
            raise AdmissionScopeError
        row = _pending_for_conversation(session, conversation_id, user_id, tenant_id)
        return _view(row, session) if row is not None else None


def read_cursorless_resume(
    conversation_id: int, user_id: str, tenant_id: str,
) -> PreparedTurn | LegacyResumeReceipt | LegacyTerminalMessage | str | None:
    with get_db_session() as session:
        conversation = _owned(session, conversation_id, user_id, tenant_id, lock=True)
        if conversation is None:
            raise AdmissionScopeError
        if not ENABLE_AGENT_WORKBENCH and conversation.workbench_config:
            raise WorkbenchError("WORKBENCH_DISABLED", status_code=404)
        return cursorless_resume_in_session(session, conversation_id, user_id, tenant_id)


def read_legacy_resume_index(conversation_id: int, message_id: int, user_id: str, tenant_id: str) -> int | None:
    with get_db_session() as session:
        if _owned(session, conversation_id, user_id, tenant_id) is None:
            raise AdmissionScopeError
        return legacy_resume_index_in_session(session, conversation_id, message_id, user_id)


def read_workbench_image_mounts(
    lookup: WorkbenchSkillLookup, user_id: str, tenant_id: str,
) -> dict[int, dict] | None:
    """Read current mounts for the conversation of an admitted image-producing run."""
    admission, conversation, message = ConversationRunAdmission, ConversationRecord, ConversationMessage
    with get_db_session() as session:
        if not tenant_membership_matches(session, user_id, tenant_id):
            return None
        config = session.scalar(select(conversation.workbench_config).select_from(conversation).join(
            admission, admission.conversation_id == conversation.conversation_id,
        ).join(message, message.message_id == admission.prepared_assistant_id).where(
            admission.run_id == lookup.run_id, admission.conversation_id == lookup.conversation_id,
            admission.created_by == user_id, admission.tenant_id == tenant_id, admission.status == "admitted",
            admission.delete_flag == "N", conversation.created_by == user_id, conversation.delete_flag == "N",
            conversation.workbench_config_version == lookup.workbench_version,
            message.conversation_id == conversation.conversation_id, message.created_by == user_id,
            message.message_role == "assistant", message.delete_flag == "N",
        ))
        mounts = (
            WorkbenchSessionConfig.model_validate(
                open_workbench_config(config, conversation_mount_scope(user_id, lookup.conversation_id)),
            ).skill_mounts if config is not None
            else read_automation_workbench_mounts(session, lookup, user_id, tenant_id)
        )
        return {mount.skill_id: mount.config_values for mount in mounts} if mounts is not None else None


def stage_turn(*args, **kwargs) -> PreparedTurn:
    return _stage_turn(*args, create_conversation=create_conversation, **kwargs)


def read_background_turn(scope, reference, user_id, tenant_id) -> PreparedTurn | None:
    with get_db_session() as session:
        if _owned(session, reference.conversation_id, user_id, tenant_id) is None:
            raise AdmissionScopeError
        admission = ConversationRunAdmission
        row = session.scalar(select(admission).where(
            admission.scope_sha256 == scope, admission.run_id == reference.run_id,
            admission.conversation_id == reference.conversation_id, admission.created_by == user_id,
            admission.tenant_id == tenant_id, admission.delete_flag == "N",
            admission.status.in_(("dispatching", "admitted")),
        ))
        if row is None:
            return None
        if row.prepared_message_index is not None:
            return _view(row, session)
        message = ConversationMessage
        index = session.scalar(select(message.message_index).where(
            message.message_id == row.prepared_assistant_id, message.conversation_id == reference.conversation_id,
            message.created_by == user_id, message.message_source == "AUTOMATION",
            message.message_role == "assistant", message.delete_flag == "N",
        ))
        return _view(row, session, message_index=index) if type(index) is int else None


def read_prepared_turn(reference: AgentRunReference, user_id: str, tenant_id: str) -> PreparedTurn | None:
    with get_db_session() as session:
        if _owned(session, reference.conversation_id, user_id, tenant_id) is None:
            raise AdmissionScopeError
        admission = ConversationRunAdmission
        row = session.scalar(_pending(
            admission.run_id == reference.run_id, admission.conversation_id == reference.conversation_id,
            admission.created_by == user_id, admission.tenant_id == tenant_id,
        ))
        return _view(row, session) if row is not None else None


def confirm_turn(turn: PreparedTurn) -> PreparedTurn | None:
    conversation_id = turn.reference.conversation_id
    with get_db_session() as session:
        _lock_conversation_limit_scope(session, f"conversation-turn-limit:{conversation_id}")
        conversation = _owned(session, conversation_id, turn.user_id, turn.tenant_id, lock=True)
        if conversation is None:
            raise AdmissionScopeError
        return confirm_turn_in_session(session, conversation, turn)


def close_turn(
    turn: PreparedTurn, *, failure_status: str | None = None, only_unconfirmed: bool = False,
) -> None:
    with get_db_session() as session:
        conversation = _owned(session, turn.reference.conversation_id, turn.user_id, turn.tenant_id, lock=True)
        close_prepared_turn(
            session, conversation, turn.reference, turn.user_id, turn.tenant_id,
            failure_status=failure_status, only_unconfirmed=only_unconfirmed,
        )


def pending_turns(after_run_id: str, limit: int) -> list[PreparedTurn]:
    admission = ConversationRunAdmission
    with get_db_session() as session:
        rows = session.scalars(
            _pending(admission.run_id > after_run_id).order_by(admission.run_id).limit(limit)
        )
        return [_view(row, session) for row in rows]
