# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Management-owned public conversation admission and projection markers."""

import json
from datetime import datetime, timezone

from sqlalchemy import func, or_, select

from contracts.agent import WorkbenchSessionConfig
from contracts.agentos import AgentRunReference, WorkbenchSkillLookup
from contracts.automation import AutomationProposalStatus
from contracts.constants.environment import ENABLE_AGENT_WORKBENCH
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException, WorkbenchError
from contracts.runtime_metadata import strip_reserved_runtime_metadata_fields
from infrastructure.rdb.agent_admission import AdmissionScopeError, ConversationRunAdmission
from infrastructure.rdb.conversation_admission_state import (
    LegacyResumeReceipt as LegacyResumeReceipt,
    LegacyTerminalMessage as LegacyTerminalMessage,
    NO_ASSISTANT_MESSAGE as NO_ASSISTANT_MESSAGE,
    PreparedTurn as PreparedTurn,
    PreparedTurnConflict as PreparedTurnConflict,
    SavedUserTurn as SavedUserTurn,
    confirm_turn_in_session,
    require_metadata_version as _require_metadata_version,
    require_saved_head as _require_saved_head,
    require_workbench_version as _require_workbench_version,
    saved_user_message as _saved_user_message,
    close_prepared_turn,
    cursorless_resume_in_session,
    legacy_resume_index_in_session,
    next_message_index_in_session as _next_index,
    owned_conversation,
    pending_prepared_turn as _pending,
    pending_for_conversation as _pending_for_conversation,
    prepared_turn_scope,
    prepared_turn_view as _view,
)
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.conversation_message_write import (
    enforce_conversation_turn_limit as _enforce_conversation_turn_limit,
    resolve_clarification_response as _resolve_clarification_response,
)
from infrastructure.rdb.conversation_record import ConversationMessage, ConversationRecord
from infrastructure.rdb.conversation_state import tenant_membership_matches
from infrastructure.rdb.workbench_mounts import read_automation_workbench_mounts
from management.db.automation.models import AgentAutomationProposal
from management.db.conversation.models import ConversationMessageUnit
from management.db.conversation.repository import (
    _lock_conversation_limit_scope, create_conversation,
)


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
            WorkbenchSessionConfig.model_validate(config).skill_mounts if config is not None
            else read_automation_workbench_mounts(session, lookup, user_id, tenant_id)
        )
        return {mount.skill_id: mount.config_values for mount in mounts} if mounts is not None else None


def stage_turn(
    scope: str, reference: AgentRunReference, user_id: str, tenant_id: str, message_index: int, user_turn: dict,
    *, initial_title: str | None = None, saved_user: SavedUserTurn | None = None, omitted_user: bool = False,
    background_run: bool = False,
    selected_model_id: int | None = None, model_parameter_preferences: dict | None = None,
) -> PreparedTurn:
    if background_run and (not omitted_user or initial_title is not None or saved_user is not None):
        raise PreparedTurnConflict
    if omitted_user and ((initial_title is None and not background_run) or saved_user is not None or type(message_index) is not int
                         or message_index < 0 or message_index % 2):
        raise PreparedTurnConflict
    if saved_user is not None and (initial_title is not None or saved_user.message_index != message_index):
        raise PreparedTurnConflict
    admission = ConversationRunAdmission
    workbench = user_turn.get("workbench_update")
    knowledge = user_turn.get("knowledge_update")
    clarification = user_turn.get("clarification_response")
    if (metadata := user_turn.get("metadata_update")) is not None:
        user_turn = {
            **user_turn,
            "metadata_update": {**metadata, "value": strip_reserved_runtime_metadata_fields(metadata["value"])},
        }
    with get_db_session() as session:
        if initial_title is None:
            if _owned(session, reference.conversation_id, user_id, tenant_id) is None:
                raise AdmissionScopeError
            # Keep the legacy order of quota lock followed by conversation row.
            if saved_user is None and not background_run:
                _enforce_conversation_turn_limit(session, reference.conversation_id, "user", user_id)
            else:
                _lock_conversation_limit_scope(session, f"conversation-turn-limit:{reference.conversation_id}")
            conversation = _owned(session, reference.conversation_id, user_id, tenant_id, lock=True)
            if conversation is None:
                raise AdmissionScopeError
            if session.scalar(_pending(admission.conversation_id == reference.conversation_id).limit(1)) is not None:
                raise PreparedTurnConflict
            if saved_user is None and not background_run:
                if _next_index(session, reference.conversation_id) != message_index:
                    raise PreparedTurnConflict
            elif saved_user is not None:
                _require_saved_head(session, reference.conversation_id, user_id, saved_user, user_turn)
            if workbench is not None:
                _require_workbench_version(conversation, workbench["expected_version"], workbench["config"])
            if knowledge is not None and conversation.knowledge_scope != knowledge["expected"]:
                raise PreparedTurnConflict
            if (metadata_update := user_turn.get("metadata_update")) is not None:
                _require_metadata_version(conversation, metadata_update["expected_version"])
            if clarification is not None and saved_user is None:
                resolved = _resolve_clarification_response(
                    session, reference.conversation_id, user_id, "user", clarification,
                )
                source_id = resolved.pop("source_message_id")
                user_turn = {
                    **user_turn, "clarification_response": resolved, "clarification_source_id": source_id,
                }
        elif clarification is not None:
            raise AppException(ErrorCode.COMMON_VALIDATION_ERROR, "Clarification requires an existing conversation")
        elif not tenant_membership_matches(session, user_id, tenant_id):
            raise AdmissionScopeError
        row = session.scalar(select(admission).where(
            admission.scope_sha256 == scope, admission.run_id == reference.run_id,
            admission.created_by == user_id, admission.tenant_id == tenant_id,
            admission.delete_flag == "N", admission.status == "pending",
        ).with_for_update())
        if row is None or row.conversation_id is not None:
            raise AdmissionScopeError
        if initial_title is not None:
            if message_index != 0 and not omitted_user:
                raise PreparedTurnConflict
            create_conversation(
                initial_title, user_id, agent_id=user_turn["agent_id"], chat_mode=user_turn["chat_mode"],
                workbench_config=workbench["config"] if workbench is not None else None,
                knowledge_scope=(workbench["config"].get("knowledge_scope") if workbench is not None
                                 else knowledge["value"] if knowledge is not None else None),
                reserved_conversation_id=reference.conversation_id, db_session=session,
                **({"selected_model_id": selected_model_id} if selected_model_id is not None else {}),
                **({"model_parameter_preferences": model_parameter_preferences} if model_parameter_preferences else {}),
            )
        row.status = "dispatching"
        row.conversation_id = reference.conversation_id
        row.prepared_automation_context = user_turn.get("automation")
        row.prepared_user_turn = {
            **{key: value for key, value in user_turn.items() if key != "automation"},
            "new_conversation": initial_title is not None,
        }
        if omitted_user:
            row.prepared_user_turn = {**row.prepared_user_turn, "omitted_user": True}
        if background_run:
            row.prepared_user_turn = {
                **row.prepared_user_turn, "background_run": True, "source_user_message_source": "AUTOMATION",
            }
        if saved_user is not None:
            row.prepared_user_turn = {
                **row.prepared_user_turn, "source_user_message_id": saved_user.message_id,
                "source_user_message_source": saved_user.message_source,
            }
        row.prepared_message_index = message_index + 1
        row.update_time = datetime.now(timezone.utc).replace(tzinfo=None)
        return _view(row, session)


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

def automation_turn(reference: AgentRunReference, user_id: str, tenant_id: str) -> PreparedTurn | None:
    admission = ConversationRunAdmission
    with get_db_session() as session:
        if _owned(session, reference.conversation_id, user_id, tenant_id) is None:
            return None
        row = session.scalar(_pending(
            admission.run_id == reference.run_id, admission.conversation_id == reference.conversation_id,
            admission.created_by == user_id, admission.tenant_id == tenant_id,
            admission.prepared_automation_context.is_not(None),
        ))
        return _view(row, session) if row is not None else None


def automation_source(turn: PreparedTurn) -> dict | None:
    with get_db_session() as session:
        if _owned(session, turn.reference.conversation_id, turn.user_id, turn.tenant_id) is None:
            return None
        row = session.scalar(_pending(*_turn_scope(turn)))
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
