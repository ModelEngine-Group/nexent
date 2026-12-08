# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Management-owned public conversation admission and projection markers."""

import json
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import func, or_, select, update

from contracts.agent import WorkbenchSessionConfig
from contracts.agentos import AgentRunReference, WorkbenchSkillLookup, WorkbenchSkillMounts
from contracts.automation import AutomationProposalStatus
from contracts.constants.environment import ENABLE_AGENT_WORKBENCH
from contracts.conversation import MessageSource
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException, RuntimeMetadataVersionConflict, WorkbenchConfigVersionConflict, WorkbenchError
from contracts.runtime_metadata import strip_reserved_runtime_metadata_fields
from infrastructure.rdb.agent_admission import AdmissionScopeError, ConversationRunAdmission
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.conversation_record import ConversationMessage, ConversationRecord
from infrastructure.rdb.conversation_state import tenant_membership_matches
from management.db.automation.models import AgentAutomationProposal
from management.db.automation.repository import read_running_workbench_execution
from management.db.conversation.models import ConversationMessageUnit
from management.db.conversation.projection_receipt import ConversationProjectionReceipt
from management.db.conversation.repository import (
    _assert_workbench_topology, _enforce_conversation_turn_limit, _lock_conversation_limit_scope,
    _resolve_clarification_response,
    create_conversation, create_conversation_message, resolve_conversation_retry_user,
)


class PreparedTurnConflict(ValueError):
    """The conversation changed before the prepared turn could be accepted."""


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
class SavedUserTurn:
    message_id: int
    message_index: int
    message_source: str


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


def _owned(session, conversation_id, user_id, tenant_id, *, lock=False):
    if not tenant_membership_matches(session, user_id, tenant_id):
        return None
    statement = select(ConversationRecord).where(
        ConversationRecord.conversation_id == conversation_id,
        ConversationRecord.created_by == user_id,
        ConversationRecord.delete_flag == "N",
    )
    return session.scalar(statement.with_for_update() if lock else statement)


def _next_index(session, conversation_id):
    last = session.scalar(select(func.max(ConversationMessage.message_index)).where(
        ConversationMessage.conversation_id == conversation_id, ConversationMessage.delete_flag == "N",
    ))
    return 0 if last is None else 2 * (last // 2 + 1)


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


def _saved_user_message(session, conversation_id, user_id, message_index, query, files):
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


def _retry_user_turn(session, conversation_id, user_id, message_id, message_index, query, files):
    resolved_id, resolved_index = resolve_conversation_retry_user(
        conversation_id, user_id, message_id, message_index, query, files, db_session=session,
    )
    source = session.get(ConversationMessage, resolved_id).message_source or MessageSource.CHAT
    return SavedUserTurn(resolved_id, resolved_index, source)


def read_retry_user_turn(conversation_id, user_id, tenant_id, message_id, message_index, query, files) -> SavedUserTurn:
    """Resolve an explicit public retry target within the caller's tenant."""
    with get_db_session() as session:
        if _owned(session, conversation_id, user_id, tenant_id) is None:
            raise AdmissionScopeError
        return _retry_user_turn(session, conversation_id, user_id, message_id, message_index, query, files)


def _require_retry_user(session, conversation_id, user_id, source, user_turn):
    try:
        current = _retry_user_turn(session, conversation_id, user_id, source.message_id, source.message_index,
                                   user_turn["query"], user_turn["minio_files"])
    except AppException as exc:
        if exc.error_code != ErrorCode.COMMON_VALIDATION_ERROR:
            raise
        raise PreparedTurnConflict from exc
    if current != source:
        raise PreparedTurnConflict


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


def _require_saved_head(session, conversation_id, user_id, source, user_turn):
    current = _saved_user_message(
        session, conversation_id, user_id, source.message_index, user_turn["query"], user_turn["minio_files"],
    )
    message = ConversationMessage
    head = session.scalar(select(message.message_id).where(
        message.conversation_id == conversation_id, message.delete_flag == "N",
    ).order_by(message.message_index.desc(), message.message_id.desc()).limit(1))
    if current != source or head != source.message_id:
        raise PreparedTurnConflict


def _view(row, session, *, message_index=None):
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


def _pending(*conditions):
    admission = ConversationRunAdmission
    return select(admission).where(
        admission.prepared_message_index.is_not(None), admission.delete_flag == "N", *conditions,
    )


def _pending_for_conversation(session, conversation_id, user_id, tenant_id):
    admission = ConversationRunAdmission
    return session.scalar(_pending(
        admission.conversation_id == conversation_id,
        admission.created_by == user_id, admission.tenant_id == tenant_id,
    ).limit(1))


def pending_turn(conversation_id: int, user_id: str, tenant_id: str) -> PreparedTurn | None:
    with get_db_session() as session:
        if _owned(session, conversation_id, user_id, tenant_id) is None:
            raise AdmissionScopeError
        row = _pending_for_conversation(session, conversation_id, user_id, tenant_id)
        return _view(row, session) if row is not None else None


def _latest_message_id(conversation_id):
    message = ConversationMessage
    return select(message.message_id).where(
        message.conversation_id == conversation_id, message.delete_flag == "N",
    ).order_by(message.message_index.desc(), message.message_id.desc()).limit(1).correlate(None).scalar_subquery()


def read_cursorless_resume(
    conversation_id: int, user_id: str, tenant_id: str,
) -> PreparedTurn | LegacyResumeReceipt | LegacyTerminalMessage | str | None:
    """Resolve a pending turn, terminal projection, or absence of an assistant."""
    admission, message = ConversationRunAdmission, ConversationMessage
    with get_db_session() as session:
        conversation = _owned(session, conversation_id, user_id, tenant_id, lock=True)
        if conversation is None:
            raise AdmissionScopeError
        if not ENABLE_AGENT_WORKBENCH and conversation.workbench_config:
            raise WorkbenchError("WORKBENCH_DISABLED", status_code=404)
        row = _pending_for_conversation(session, conversation_id, user_id, tenant_id)
        if row is not None:
            return _view(row, session)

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


def read_legacy_resume_index(conversation_id: int, message_id: int, user_id: str, tenant_id: str) -> int | None:
    """Locate the last unit of the latest assistant message bound to the old run."""
    message, unit = ConversationMessage, ConversationMessageUnit
    with get_db_session() as session:
        if _owned(session, conversation_id, user_id, tenant_id) is None:
            raise AdmissionScopeError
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


def _read_automation_workbench_mounts(session, lookup, user_id, tenant_id):
    execution = read_running_workbench_execution(
        session, lookup.run_id, lookup.conversation_id, lookup.agent_id, user_id, tenant_id,
    )
    if execution is None or execution["version"] != lookup.workbench_version:
        return None
    return WorkbenchSessionConfig.model_validate(execution["config"]).skill_mounts


def read_workbench_skill_mounts(
    lookup: WorkbenchSkillLookup, user_id: str, tenant_id: str,
) -> WorkbenchSkillMounts | None:
    """Read only the overrides owned by a staged or confirmed Workbench turn."""
    admission, conversation = ConversationRunAdmission, ConversationRecord
    with get_db_session() as session:
        if not tenant_membership_matches(session, user_id, tenant_id):
            return None
        row = session.execute(select(
            admission.status, admission.prepared_user_turn, conversation.workbench_config,
            conversation.workbench_config_version,
        ).join(conversation, conversation.conversation_id == admission.conversation_id).where(
            admission.run_id == lookup.run_id, admission.conversation_id == lookup.conversation_id,
            admission.created_by == user_id, admission.tenant_id == tenant_id,
            admission.delete_flag == "N", admission.prepared_message_index.is_not(None),
            conversation.created_by == user_id, conversation.delete_flag == "N",
        )).one_or_none()
        if row is None:
            mounts = _read_automation_workbench_mounts(session, lookup, user_id, tenant_id)
            if mounts is None:
                return None
            return WorkbenchSkillMounts(mounts=[mount.model_dump(mode="json") for mount in mounts])
        state = row.prepared_user_turn or {}
        if state.get("workbench_skill_root") != {"agent_id": lookup.agent_id, "version_no": lookup.agent_version}:
            return None
        config = None
        if row.status == "admitted" and row.workbench_config_version == lookup.workbench_version:
            config = row.workbench_config
        elif row.status == "dispatching":
            staged = state.get("workbench_update") or {}
            expected = lookup.workbench_version if state.get("new_conversation") else staged.get("expected_version")
            if staged.get("version") == lookup.workbench_version and row.workbench_config_version == expected:
                config = staged.get("config")
        if config is None:
            return None
        mounts = WorkbenchSessionConfig.model_validate(config).skill_mounts
        return WorkbenchSkillMounts(mounts=[mount.model_dump(mode="json") for mount in mounts])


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
            else _read_automation_workbench_mounts(session, lookup, user_id, tenant_id)
        )
        return {mount.skill_id: mount.config_values for mount in mounts} if mounts is not None else None


def _require_metadata_version(conversation: ConversationRecord, expected: int) -> None:
    current = conversation.runtime_metadata_version or 0
    if current != expected:
        raise RuntimeMetadataVersionConflict(current)


def _require_workbench_version(conversation: ConversationRecord, expected: int, config: dict) -> None:
    current = conversation.workbench_config_version or 0
    if current != expected:
        raise WorkbenchConfigVersionConflict(current, deepcopy(conversation.workbench_config))
    _assert_workbench_topology(conversation, config)


def stage_turn(
    scope: str, reference: AgentRunReference, user_id: str, tenant_id: str, message_index: int, user_turn: dict,
    *, initial_title: str | None = None, saved_user: SavedUserTurn | None = None, omitted_user: bool = False,
    background_run: bool = False, retry_user: bool = False,
    selected_model_id: int | None = None, model_parameter_preferences: dict | None = None,
) -> PreparedTurn:
    if background_run and (not omitted_user or initial_title is not None or saved_user is not None):
        raise PreparedTurnConflict
    if omitted_user and ((initial_title is None and not background_run) or saved_user is not None or type(message_index) is not int
                         or message_index < 0 or message_index % 2):
        raise PreparedTurnConflict
    if saved_user is not None and (initial_title is not None or saved_user.message_index != message_index):
        raise PreparedTurnConflict
    if retry_user and saved_user is None:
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
                validate_source = _require_retry_user if retry_user else _require_saved_head
                validate_source(session, reference.conversation_id, user_id, saved_user, user_turn)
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
            if retry_user:
                row.prepared_user_turn["retry_user"] = True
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


def _turn_scope(turn):
    admission = ConversationRunAdmission
    return (
        admission.run_id == turn.reference.run_id, admission.conversation_id == turn.reference.conversation_id,
        admission.created_by == turn.user_id, admission.tenant_id == turn.tenant_id, admission.delete_flag == "N",
    )


def confirm_turn(turn: PreparedTurn) -> PreparedTurn | None:
    conversation_id = turn.reference.conversation_id
    with get_db_session() as session:
        _lock_conversation_limit_scope(session, f"conversation-turn-limit:{conversation_id}")
        conversation = _owned(session, conversation_id, turn.user_id, turn.tenant_id, lock=True)
        if conversation is None:
            raise AdmissionScopeError
        row = session.scalar(select(ConversationRunAdmission).where(*_turn_scope(turn)).with_for_update())
        if row is None or (row.prepared_assistant_id is None and row.prepared_message_index is None):
            return None
        if row.prepared_message_index is None:
            return _view(row, session, message_index=turn.message_index)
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
                if _next_index(session, conversation_id) != row.prepared_message_index - 1:
                    raise PreparedTurnConflict
            else:
                validate_source = _require_retry_user if user_turn.get("retry_user") else _require_saved_head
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
                _require_workbench_version(conversation, config_version, config)
            if metadata_update is not None:
                metadata_version = metadata_update["expected_version"]
                _require_metadata_version(conversation, metadata_version)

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
                    source_message_id = create_conversation_message(user_message, turn.user_id, db_session=session, **options)
            except AppException as exc:
                if clarification is None or exc.error_code != ErrorCode.COMMON_VALIDATION_ERROR:
                    raise
                raise PreparedTurnConflict from exc
            source_options = {"message_source": MessageSource(user_turn["source_user_message_source"])} if (
                "source_user_message_source" in user_turn
            ) else {}
            row.prepared_assistant_id = create_conversation_message({
                "conversation_id": conversation_id, "message_idx": row.prepared_message_index,
                "role": "assistant", "content": "",
            }, turn.user_id, status="streaming", streaming_owner="management", db_session=session, **source_options)
            conversation.chat_mode = user_turn["chat_mode"]
            if workbench is None:
                conversation.agent_id = user_turn["agent_id"]
            row.prepared_user_turn = {
                key: user_turn[key]
                for key in (
                    "memory_agent_id", "workbench_skill_root", "source_user_message_source",
                    "background_run", "metrics_started_ns",
                ) if key in user_turn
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
        return _view(row, session)


def close_turn(turn: PreparedTurn, *, failure_status: str | None = None) -> None:
    with get_db_session() as session:
        conversation_id = turn.reference.conversation_id
        conversation = _owned(session, conversation_id, turn.user_id, turn.tenant_id, lock=True)
        row = session.scalar(_pending(*_turn_scope(turn)).with_for_update())
        if row is None:
            return
        if row.prepared_assistant_id is None:
            row.status = "rejected"
            row.journal_available = False
            if (conversation is not None and (row.prepared_user_turn or {}).get("new_conversation")
                    and _next_index(session, conversation_id) == 0):
                conversation.delete_flag = "Y"
                conversation.updated_by = turn.user_id
                row.conversation_id = None
        elif failure_status is not None and conversation is not None:
            message = ConversationMessage
            session.execute(update(message).where(
                message.message_id == row.prepared_assistant_id, message.conversation_id == conversation_id,
                message.created_by == turn.user_id, message.message_role == "assistant",
                message.streaming_owner == "management", message.status == "streaming", message.delete_flag == "N",
            ).values(status=failure_status, updated_by=turn.user_id, update_time=func.now()))
        memory_context = row.prepared_user_turn or {}
        row.prepared_user_turn = {
            key: memory_context[key] for key in (
                "omitted_user_query", "memory_agent_id", "background_run", "source_user_message_source",
            ) if key in memory_context
        } if (row.prepared_assistant_id is not None and "omitted_user_query" in memory_context
              and memory_context.get("memory_agent_id") is not None) else None
        row.prepared_automation_context = None
        row.prepared_message_index = None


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
