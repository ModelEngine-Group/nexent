# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Reserve and stage a prepared conversation before executing its Agent."""

from datetime import datetime, timezone

from contracts.agentos import AgentRunReference
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException
from contracts.runtime_metadata import strip_reserved_runtime_metadata_fields
from sqlalchemy import insert, select

from infrastructure.rdb.agent_admission import (
    AdmissionScopeError,
    ConversationRunAdmission,
)
from infrastructure.rdb.audit_fields import add_creation_tracking
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.conversation_admission_state import (
    PreparedTurn,
    PreparedTurnConflict,
    SavedUserTurn,
    owned_conversation,
    require_retry_user,
)
from infrastructure.rdb.conversation_admission_state import (
    next_message_index_in_session as _next_index,
)
from infrastructure.rdb.conversation_admission_state import (
    pending_prepared_turn as _pending,
)
from infrastructure.rdb.conversation_admission_state import (
    prepared_turn_view as _view,
)
from infrastructure.rdb.conversation_admission_state import (
    require_metadata_version as _require_metadata_version,
)
from infrastructure.rdb.conversation_admission_state import (
    require_saved_head as _require_saved_head,
)
from infrastructure.rdb.conversation_admission_state import (
    require_workbench_version as _require_workbench_version,
)
from infrastructure.rdb.conversation_message_write import (
    enforce_conversation_turn_limit as _enforce_conversation_turn_limit,
)
from infrastructure.rdb.conversation_message_write import (
    enforce_user_conversation_limit,
)
from infrastructure.rdb.conversation_message_write import (
    lock_conversation_limit_scope as _lock_conversation_limit_scope,
)
from infrastructure.rdb.conversation_message_write import (
    resolve_clarification_response as _resolve_clarification_response,
)
from infrastructure.rdb.conversation_record import ConversationRecord
from infrastructure.rdb.conversation_state import tenant_membership_matches
from infrastructure.rdb.orm import as_dict
from infrastructure.rdb.trajectory.repository import seed_conversation
from infrastructure.workbench_credentials import conversation_mount_scope, protect_workbench_config


def _owned(session, conversation_id, user_id, tenant_id, *, lock=False):
    if not tenant_membership_matches(session, user_id, tenant_id):
        return None
    return owned_conversation(session, conversation_id, user_id, lock=lock)


def allocate_conversation_id() -> int:
    sequence = ConversationRecord.__table__.c.conversation_id.default
    with get_db_session() as session:
        return session.scalar(select(sequence.next_value()))


def read_conversation_preparation_state(conversation_id: int, user_id: str, tenant_id: str) -> dict | None:
    with get_db_session() as session:
        row = _owned(session, conversation_id, user_id, tenant_id)
        return as_dict(row) if row is not None else None


def next_message_index(conversation_id: int, user_id: str, tenant_id: str) -> int:
    with get_db_session() as session:
        if _owned(session, conversation_id, user_id, tenant_id) is None:
            raise AdmissionScopeError
        return _next_index(session, conversation_id)


def _create_staged_conversation(
    title, user_id, *, agent_id, chat_mode, workbench_config, knowledge_scope,
    reserved_conversation_id, db_session, selected_model_id=None, model_parameter_preferences=None,
):
    enforce_user_conversation_limit(db_session, user_id)
    data = {
        "conversation_id": reserved_conversation_id, "conversation_title": title, "agent_id": agent_id,
        "chat_mode": chat_mode,
        "knowledge_scope": knowledge_scope, "selected_model_id": selected_model_id,
        "model_parameter_preferences": model_parameter_preferences or {}, "delete_flag": "N",
    }
    # Omit absent JSONB configuration so the column stores SQL NULL.
    if workbench_config is not None:
        data.update(
            workbench_config=protect_workbench_config(
                workbench_config, conversation_mount_scope(user_id, reserved_conversation_id),
            ),
            workbench_config_version=1,
        )
    db_session.execute(insert(ConversationRecord).values(**add_creation_tracking(data, user_id)))
    seed_conversation(db_session, reserved_conversation_id, user_id, agent_id)


def stage_turn(
    scope: str, reference: AgentRunReference, user_id: str, tenant_id: str, message_index: int, user_turn: dict,
    *, initial_title: str | None = None, saved_user: SavedUserTurn | None = None, omitted_user: bool = False,
    background_run: bool = False, retry_user: bool = False,
    selected_model_id: int | None = None, model_parameter_preferences: dict | None = None,
    create_conversation=_create_staged_conversation, first_lease: str | None = None, first_opening_events=None,
) -> PreparedTurn:
    if background_run and (not omitted_user or initial_title is not None or saved_user is not None):
        raise PreparedTurnConflict
    if omitted_user and ((initial_title is None and not background_run) or saved_user is not None or type(message_index) is not int
                         or message_index < 0 or message_index % 2):
        raise PreparedTurnConflict
    if saved_user is not None and (
        (initial_title is not None and first_lease is None) or saved_user.message_index != message_index
    ):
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
        previous_workbench = None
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
            if session.scalar(select(admission.run_id).where(
                admission.conversation_id == reference.conversation_id,
                admission.status.in_(("first_queued", "first_preparing")),
                admission.delete_flag == "N",
            ).limit(1)) is not None:
                raise PreparedTurnConflict
            if saved_user is None and not background_run:
                if _next_index(session, reference.conversation_id) != message_index:
                    raise PreparedTurnConflict
            elif saved_user is not None:
                validate_source = require_retry_user if retry_user else _require_saved_head
                validate_source(session, reference.conversation_id, user_id, saved_user, user_turn)
            if workbench is not None:
                _require_workbench_version(conversation, workbench["expected_version"], workbench["config"])
                previous_workbench = conversation.workbench_config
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
            admission.delete_flag == "N",
            admission.status == ("first_preparing" if first_lease is not None else "pending"),
        ).with_for_update())
        if row is None:
            raise AdmissionScopeError
        if first_lease is not None:
            data = row.prepared_user_turn or {}
            if (row.conversation_id != reference.conversation_id or data.get("first_lease") != first_lease
                    or saved_user is None or saved_user.message_id != data.get("first_user_message_id")):
                raise AdmissionScopeError
            conversation = _owned(session, reference.conversation_id, user_id, tenant_id, lock=True)
            if conversation is None:
                raise PreparedTurnConflict
            _require_saved_head(session, reference.conversation_id, user_id, saved_user, user_turn)
            conversation.agent_id = user_turn["agent_id"]
            if workbench is not None:
                previous_workbench = conversation.workbench_config
                conversation.workbench_config_version = workbench["version"]
                conversation.knowledge_scope = workbench["config"].get("knowledge_scope")
            elif knowledge is not None:
                conversation.knowledge_scope = knowledge["value"]
            conversation.selected_model_id = selected_model_id
            conversation.model_parameter_preferences = model_parameter_preferences or {}
        elif row.conversation_id is not None:
            raise AdmissionScopeError
        elif initial_title is not None:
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
        if initial_title is None:
            row.evolution_enabled_at_admission = conversation.online_evolution_enabled
            row.evolution_epoch = conversation.online_evolution_epoch
        if workbench is not None:
            protected_config = protect_workbench_config(
                workbench["config"], conversation_mount_scope(user_id, reference.conversation_id),
                previous=previous_workbench,
            )
            if first_lease is not None:
                conversation.workbench_config = protected_config
            user_turn = {**user_turn, "workbench_update": {**workbench, "config": protected_config}}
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
        if first_lease is not None:
            row.prepared_user_turn["first_submission"] = True
            row.prepared_user_turn["first_opening_events"] = first_opening_events
        row.prepared_message_index = message_index + 1
        row.update_time = datetime.now(timezone.utc).replace(tzinfo=None)
        return _view(row, session)
