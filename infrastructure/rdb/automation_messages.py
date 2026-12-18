# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Atomic creation of an automation message and its run reference."""

from dataclasses import dataclass
from datetime import datetime, timezone

from agentos.ingress.automation import AutomationPreparedSource
from contracts.conversation.messages import MessageSource
from contracts.errors.exceptions import (
    AutomationCapabilityBindingInvalidError,
    AutomationNotFoundError,
    RunModelControlsError,
)
from sqlalchemy import insert, select, update

from infrastructure.automation_execution import automation_task_revision
from infrastructure.rdb.audit_fields import add_creation_tracking, add_update_tracking
from infrastructure.rdb.automation_execution import (
    lease_is_unexpired,
    task_run_transaction,
    update_run,
)
from infrastructure.rdb.automation_ownership import (
    AgentAutomationRun,
    AgentAutomationTask,
)
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.conversation_admission_state import (
    next_message_index_in_session,
)
from infrastructure.rdb.conversation_history import read_historical_context_in_session
from infrastructure.rdb.conversation_message_write import insert_conversation_message
from infrastructure.rdb.conversation_record import (
    ConversationMessage,
    ConversationMessageUnit,
    ConversationRecord,
)
from infrastructure.rdb.conversation_state import tenant_membership_matches
from infrastructure.rdb.orm import as_dict
from infrastructure.rdb.workbench_mounts import workbench_execution_config


@dataclass(frozen=True)
class SavedAutomationTurn:
    task: dict
    run: dict
    conversation: dict
    history: dict


def _validate_manual_source(task, run, conversation, message, source, user_id):
    if (
        automation_task_revision(task) != source.task_revision
        or message is None
        or message.message_id != source.message_id
        or message.conversation_id != run["conversation_id"]
        or message.created_by != user_id
        or message.delete_flag != "N"
        or message.message_role != "user"
        or message.message_source != MessageSource.AUTOMATION.value
        or message.message_content != run["generated_prompt"]
        or message.message_content != task["instruction"].strip()
    ):
        raise AutomationCapabilityBindingInvalidError("Automation preparation has changed.")
    if conversation.selected_model_id != source.model_id:
        raise RunModelControlsError("model_not_available")


def read_manual_automation_turn(
    task_id: int, run_id: int, source: AutomationPreparedSource, user_id: str, tenant_id: str,
) -> SavedAutomationTurn | None:
    """Load the admitted task, source and prior history under one execution scope."""
    task, run, conversation, message = AgentAutomationTask, AgentAutomationRun, ConversationRecord, ConversationMessage
    with get_db_session() as session:
        if not tenant_membership_matches(session, user_id, tenant_id):
            raise AutomationNotFoundError("Automation run not found.")
        row = session.execute(
            select(task, run, conversation, message)
            .select_from(run)
            .join(task, task.task_id == run.task_id)
            .join(conversation, conversation.conversation_id == run.conversation_id)
            .outerjoin(message, message.message_id == run.user_message_id)
            .where(
                task.task_id == task_id, task.tenant_id == tenant_id, task.user_id == user_id, task.delete_flag == "N",
                run.run_id == run_id, run.tenant_id == tenant_id, run.user_id == user_id, run.delete_flag == "N",
                run.trigger_type == "MANUAL", run.conversation_id == task.conversation_id,
                conversation.created_by == user_id, conversation.delete_flag == "N",
            ),
        ).one_or_none()
        if row is None:
            raise AutomationNotFoundError("Automation run not found.")
        task_row, run_row, conversation_row, source_row = row
        if run_row.status != "RUNNING":
            return None
        task_data, run_data = as_dict(task_row), as_dict(run_row)
        _validate_manual_source(task_data, run_data, conversation_row, source_row, source, user_id)
        history = read_historical_context_in_session(session, run_row.conversation_id, source.message_id, user_id)
        if history is None or history["current_user_message_index"] != source_row.message_index:
            raise AutomationCapabilityBindingInvalidError("Automation source changed while reading history.")
        return SavedAutomationTurn(task_data, run_data, as_dict(conversation_row), history)


def bind_manual_automation_projection(
    task_id: int, run_id: int, source: AutomationPreparedSource, user_id: str, tenant_id: str, *,
    runtime_run_id: str, assistant_message_index: int, workbench_version: int | None, memory_agent_id: int | None,
) -> tuple[dict, bool]:
    """Commit the writeback reservation under the same task/run locks as cancellation."""
    with task_run_transaction(task_id, tenant_id, user_id, run_id) as (session, task, run):
        if (
            task is None or run is None or run["trigger_type"] != "MANUAL"
            or run["conversation_id"] != task["conversation_id"] or run["runtime_run_id"] != runtime_run_id
            or not tenant_membership_matches(session, user_id, tenant_id)
        ):
            raise AutomationNotFoundError("Automation run not found.")
        if run["status"] != "RUNNING":
            return run, False
        conversation = session.scalar(select(ConversationRecord).where(
            ConversationRecord.conversation_id == run["conversation_id"], ConversationRecord.created_by == user_id,
            ConversationRecord.delete_flag == "N",
        ).with_for_update())
        if conversation is None:
            raise AutomationNotFoundError("Automation conversation not found.")
        message = session.get(ConversationMessage, run["user_message_id"]) if run["user_message_id"] is not None else None
        _validate_manual_source(task, run, conversation, message, source, user_id)
        execution = workbench_execution_config(
            task["runtime_snapshot"], conversation.workbench_config, conversation.workbench_config_version,
        )
        if (
            (execution is not None and conversation.workbench_config is None)
            or (execution["version"] if execution is not None else None) != workbench_version
            or message.message_index + 1 != assistant_message_index
        ):
            raise AutomationCapabilityBindingInvalidError("Automation projection source has changed.")
        if run["projection_message_index"] is not None:
            if (run["projection_message_index"], run["projection_memory_agent_id"]) != (
                assistant_message_index, memory_agent_id,
            ):
                raise AutomationCapabilityBindingInvalidError("Automation projection is already bound.")
            return run, True
        saved = update_run(
            run_id, {"projection_message_index": assistant_message_index, "projection_memory_agent_id": memory_agent_id},
            user_id, expected_statuses=["RUNNING"], tenant_id=tenant_id, db_session=session,
        )
        return (saved, True) if saved is not None else (run, False)


def create_run_message(
    run_id: int, message_data: dict, user_id: str, tenant_id: str,
    *, lease_owner: str | None = None, expected_task_revision: str | None = None,
) -> int:
    """Serialize with deletion and cancellation; commit both records or neither."""
    role = message_data["role"]
    if role not in {"user", "assistant"}:
        raise ValueError("Unsupported automation message role")
    conversation_id = int(message_data["conversation_id"])
    field = "user_message_id" if role == "user" else "assistant_message_id"
    with get_db_session() as session:
        if lease_owner is not None or expected_task_revision is not None:
            run_task_id = select(AgentAutomationRun.task_id).where(
                AgentAutomationRun.run_id == run_id, AgentAutomationRun.tenant_id == tenant_id,
                AgentAutomationRun.user_id == user_id, AgentAutomationRun.delete_flag == "N",
            ).scalar_subquery()
            task = session.execute(select(AgentAutomationTask).where(
                AgentAutomationTask.task_id == run_task_id, AgentAutomationTask.tenant_id == tenant_id,
                AgentAutomationTask.user_id == user_id, AgentAutomationTask.delete_flag == "N",
            ).with_for_update()).scalar_one_or_none()
            if lease_owner is not None and (task is None or task.lock_owner != lease_owner or task.lock_until is None):
                raise ValueError("Automation task lease is no longer owned")
            if expected_task_revision is not None and (
                task is None or automation_task_revision(as_dict(task)) != expected_task_revision
            ):
                raise ValueError("Automation task changed during preparation")
        # All message writers lock the conversation before messages. The run
        # lock prevents creation after cancellation and serializes retries.
        conversation = session.execute(select(ConversationRecord.conversation_id).where(
            ConversationRecord.conversation_id == conversation_id,
            ConversationRecord.created_by == user_id,
            ConversationRecord.delete_flag == "N",
        ).with_for_update()).scalar_one_or_none()
        if conversation is None:
            raise ValueError("Automation conversation is unavailable")
        run = session.execute(select(AgentAutomationRun).where(
            AgentAutomationRun.run_id == run_id,
            AgentAutomationRun.conversation_id == conversation_id,
            AgentAutomationRun.tenant_id == tenant_id,
            AgentAutomationRun.user_id == user_id,
            AgentAutomationRun.delete_flag == "N",
        ).with_for_update()).scalar_one_or_none()
        if run is None or run.status != "RUNNING":
            raise ValueError("Automation run is no longer active")
        if lease_owner is not None and (
            task.status != "ACTIVE" or task.next_fire_at != run.scheduled_fire_at
            or not lease_is_unexpired(session, task.lock_until)
        ):
            raise ValueError("Automation task lease is no longer owned")
        message_id = getattr(run, field)
        if message_id is not None:
            existing = session.execute(select(ConversationMessage).where(
                ConversationMessage.message_id == message_id,
                ConversationMessage.conversation_id == conversation_id,
                ConversationMessage.created_by == user_id,
                ConversationMessage.message_role == role,
                ConversationMessage.message_source == MessageSource.AUTOMATION.value,
                ConversationMessage.delete_flag == "N",
            )).scalar_one_or_none()
            if existing is None or (role == "user" and existing.message_content != message_data["content"]):
                raise ValueError("Automation message reference conflicts with this execution")
            return message_id
        if role == "assistant":
            prompt_index = session.execute(select(ConversationMessage.message_index).where(
                ConversationMessage.message_id == run.user_message_id,
                ConversationMessage.conversation_id == conversation_id,
                ConversationMessage.created_by == user_id,
                ConversationMessage.message_role == "user",
                ConversationMessage.message_source == MessageSource.AUTOMATION.value,
                ConversationMessage.delete_flag == "N",
            )).scalar_one_or_none()
            if prompt_index is None:
                raise ValueError("Automation prompt is unavailable")
            message_data = {**message_data, "message_idx": prompt_index + 1}
        else:
            message_data = {**message_data, "message_idx": next_message_index_in_session(session, conversation_id)}
        message_id = insert_conversation_message(
            session, message_data, user_id, status="completed" if role == "user" else "streaming",
            message_source=MessageSource.AUTOMATION,
        )
        values = {field: message_id, "update_time": datetime.now(timezone.utc)}
        if role == "user":
            unit = add_creation_tracking({
                "message_id": message_id, "conversation_id": conversation_id, "unit_index": 0,
                "unit_type": "automation_prompt", "unit_content": message_data["content"],
                "unit_status": "completed", "delete_flag": "N",
            }, user_id)
            session.execute(insert(ConversationMessageUnit).values(**unit))
            values["generated_prompt"] = message_data["content"]
        session.execute(update(AgentAutomationRun).where(
            AgentAutomationRun.run_id == run_id,
        ).values(**add_update_tracking(values, user_id)))
        return message_id
