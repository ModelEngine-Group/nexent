# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Read and persist Creator conversations without a service dependency."""

import json
from dataclasses import dataclass

from sqlalchemy import func, insert, select, update

from contracts.agent.requests import WorkbenchSessionConfig
from infrastructure.rdb.agent_execution import require_execution_assistant
from infrastructure.rdb.agent_record import AgentInfo
from infrastructure.rdb.audit_fields import add_creation_tracking, add_update_tracking
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.conversation_message_write import (
    enforce_user_conversation_limit, insert_conversation_message, lock_conversation_limit_scope, touch_conversation_activity,
)
from infrastructure.rdb.conversation_record import ConversationMessage, ConversationMessageUnit, ConversationRecord
from infrastructure.rdb.conversation_source import ConversationSourceImage, ConversationSourceSearch
from infrastructure.rdb.conversation_state import tenant_membership_matches
from infrastructure.rdb.orm import as_dict


def delete_owned_conversations(session, conversation_ids, user_id):
    ids = [int(value) for value in conversation_ids]
    if not ids:
        return []
    record = ConversationRecord
    owned = session.execute(select(record.conversation_id).where(
        record.conversation_id.in_(ids), record.created_by == user_id, record.delete_flag == "N",
    ).order_by(record.conversation_id.asc()).with_for_update()).all()
    owned_ids = [row[0] for row in owned]
    if not owned_ids:
        return []

    data = {"delete_flag": "Y", "update_time": func.current_timestamp()}
    if user_id:
        data = add_update_tracking(data, user_id)
    session.execute(update(record).where(record.conversation_id.in_(owned_ids), record.delete_flag == "N").values(data))

    from infrastructure.rdb.trajectory.repository import delete_summaries

    delete_summaries(session, owned_ids, user_id)
    for child in (ConversationMessage, ConversationMessageUnit, ConversationSourceSearch, ConversationSourceImage):
        session.execute(update(child).where(child.conversation_id.in_(owned_ids), child.delete_flag == "N").values(data))
    return owned_ids


def lock_creator_history(session, user_id, executor_id, target):
    lock_conversation_limit_scope(session, f"creator-history:{user_id}:{executor_id}:{target['type']}:{target['id']}")


def retain_owned_creator_histories(session, user_id, executor_id, target, *, delete=delete_owned_conversations):
    if not user_id or not executor_id or not target or target.get("type") not in ("agent", "skill"):
        return
    lock_creator_history(session, user_id, executor_id, target)
    record = ConversationRecord
    excess = session.scalars(select(record.conversation_id).where(
        record.created_by == user_id, record.agent_id == executor_id, record.target == target, record.delete_flag == "N",
    ).order_by(func.coalesce(record.last_activity_time, record.create_time).desc(), record.conversation_id.desc()).offset(3)).all()
    if excess:
        delete(session, excess, user_id)


def creation_conversation_details(mode, query, workbench_config, *, retrying=False):
    if mode not in {"agent_create", "skill_create"}:
        raise ValueError("Unsupported Workbench creation mode")
    if retrying:
        raise ValueError("Cannot retry without a creation conversation")
    config = None
    if workbench_config is not None:
        config = WorkbenchSessionConfig.model_validate(workbench_config).model_dump(mode="json")
        if config["mode"] != mode:
            raise ValueError("Invalid creation configuration")
    title = "新对话" if config is not None else (" ".join(query.split()) or "新对话")[:100]
    return title, config


def _file_object_names(files):
    if isinstance(files, str):
        try:
            files = json.loads(files)
        except ValueError:
            return []
    if not isinstance(files, list):
        return []
    return [item if isinstance(item, str) else str(item.get("object_name") or "") for item in files]


def creator_retry_turn(records, query, minio_files, retry_user_message_id, retry_message_index):
    user_record = next((item for item in records if item.get("role") == "user" and (
        item.get("message_id") == retry_user_message_id if retry_user_message_id is not None
        else item.get("message_index") == retry_message_index
    )), None)
    if (
        user_record is None
        or (retry_message_index is not None and user_record.get("message_index") != retry_message_index)
        or user_record.get("message_content") != query
        or _file_object_names(user_record.get("minio_files")) != _file_object_names(minio_files)
    ):
        raise ValueError("Invalid creation retry target")
    assistant_index = int(user_record["message_index"]) + 1
    if not any(item.get("role") == "assistant" and item.get("message_index") == assistant_index for item in records):
        raise ValueError("Creation retry target has no assistant response")
    return user_record, assistant_index


def create_runtime_creator_conversation(request, *, kind, user_id, tenant_id, executor_id, target):
    """Allocate an owned Creator conversation with the standard quota and retention."""
    title, config = creation_conversation_details(
        f"{kind}_create", request.query, request.workbench_config,
        retrying=request.retry_user_message_id is not None or request.retry_message_index is not None,
    )
    with get_db_session() as session:
        if not tenant_membership_matches(session, user_id, tenant_id):
            raise PermissionError("Conversation is not accessible")
        enforce_user_conversation_limit(session, user_id)
        if target is not None:
            lock_creator_history(session, user_id, executor_id, target)
        data = add_creation_tracking({
            "conversation_title": title, "agent_id": executor_id, "selected_model_id": request.model_id,
            "model_parameter_preferences": request.model_parameter_preferences or {}, "delete_flag": "N",
        }, user_id)
        if target is not None:
            data.update(target=target, last_activity_time=func.timezone("UTC", func.clock_timestamp()))
        if config is not None:
            data.update(workbench_config=config, workbench_config_version=1)
        conversation_id = session.execute(insert(ConversationRecord).values(**data).returning(
            ConversationRecord.conversation_id,
        )).scalar_one()
        from infrastructure.rdb.trajectory.repository import seed_conversation

        seed_conversation(session, conversation_id, user_id, executor_id)
        retain_owned_creator_histories(session, user_id, executor_id, target)
        return conversation_id


@dataclass(frozen=True)
class CreatorTurn:
    source_message_id: int
    assistant_message_id: int


def stage_runtime_creator_turn(
    request, *, kind, user_id, tenant_id, executor_id, target, expected_target, expected_head, execution_identity=None,
):
    """Bind the validated history head and persist both sides of the turn atomically."""
    conversation_id = request.conversation_id
    message = ConversationMessage
    retrying = request.retry_user_message_id is not None or request.retry_message_index is not None
    binding_target = expected_target != target
    with get_db_session() as session:
        if binding_target:
            if retrying or target is None:
                raise ValueError("Cannot change this creation target")
            lock_creator_history(session, user_id, executor_id, target)
        lock_conversation_limit_scope(session, f"conversation-turn-limit:{conversation_id}")
        conversation = _owned(session, conversation_id, user_id, tenant_id, lock=True)
        stored_mode = (conversation.workbench_config or {}).get("mode") if conversation is not None else None
        if conversation is None or conversation.agent_id != executor_id or (stored_mode and stored_mode != f"{kind}_create"):
            raise PermissionError("Conversation is not an accessible creation session")
        if conversation.target != expected_target:
            raise ValueError("Creator target changed during preparation")
        if binding_target:
            if expected_target is not None:
                states = session.scalars(select(AgentInfo.delete_flag).where(
                    AgentInfo.tenant_id == tenant_id, AgentInfo.agent_id == expected_target["id"],
                )).all() if expected_target["type"] == "agent" else []
                if not states or any(flag != "Y" for flag in states):
                    raise ValueError("Conversation already has another target")
            conversation.target = target
            conversation.updated_by = user_id
            touch_conversation_activity(session, conversation_id, user_id)
            session.flush()
            retain_owned_creator_histories(session, user_id, executor_id, target)
        rows = session.execute(select(
            message.message_id, message.message_index, message.message_role.label("role"),
            message.message_content, message.minio_files, message.status,
        ).where(
            message.conversation_id == conversation_id, message.delete_flag == "N",
        ).order_by(message.message_index, message.message_id)).mappings().all()
        if max((row["message_id"] for row in rows), default=None) != expected_head:
            raise ValueError("Creator history changed during preparation")
        base = {"conversation_id": conversation_id}
        if retrying:
            source, assistant_index = creator_retry_turn(
                rows, request.query, request.minio_files, request.retry_user_message_id, request.retry_message_index,
            )
            source_id = source["message_id"]
        else:
            user_index = max((row["message_index"] for row in rows), default=-1) + 1
            source_id = insert_conversation_message(session, {
                **base, "message_idx": user_index, "role": "user", "content": request.query, "minio_files": request.minio_files,
            }, user_id)
            assistant_index = user_index + 1
        for row in rows:
            if row["role"] == "assistant" and row["status"] == "streaming":
                session.execute(update(message).where(message.message_id == row["message_id"], message.status == "streaming")
                                .values(**add_update_tracking({"status": "failed", "update_time": func.current_timestamp()}, user_id)))
        assistant_id = insert_conversation_message(session, {
            **base, "message_idx": assistant_index, "role": "assistant", "content": "",
        }, user_id, "streaming", execution_identity=execution_identity, streaming_owner="runtime")
        return CreatorTurn(source_id, assistant_id)


def checkpoint_creator_message(
    message_id: int, conversation_id: int, user_id: str,
    units: list[dict], content: str, status: str = "streaming", *, tenant_id: str | None = None,
    execution_identity=None, sessions=get_db_session,
) -> None:
    """Append an owned creator checkpoint and its status in one transaction."""
    if status not in {"streaming", "completed", "failed", "stopped"}:
        raise ValueError("Invalid creator checkpoint status")
    with sessions() as session:
        if tenant_id is not None and not tenant_membership_matches(session, user_id, tenant_id):
            raise ValueError("Conversation does not exist or is not accessible")
        if execution_identity is not None:
            require_execution_assistant(session, execution_identity, message_id)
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
            touch_conversation_activity(session, conversation_id, user_id)


def _owned(session, conversation_id, user_id, tenant_id, *, lock=False):
    if not tenant_membership_matches(session, user_id, tenant_id):
        return None
    statement = select(ConversationRecord).where(
        ConversationRecord.conversation_id == conversation_id,
        ConversationRecord.created_by == user_id, ConversationRecord.delete_flag == "N",
    )
    return session.scalar(statement.with_for_update() if lock else statement)


def read_creator_history(conversation_id: int, user_id: str, tenant_id: str, agent_id: int) -> dict | None:
    """Read only the Creator executor's owned messages and structured cards."""
    message, unit = ConversationMessage, ConversationMessageUnit
    with get_db_session() as session:
        conversation = _owned(session, conversation_id, user_id, tenant_id)
        if conversation is None or conversation.agent_id != agent_id:
            return None
        messages = session.execute(select(
            message.message_id, message.message_index, message.message_role.label("role"),
            message.message_content, message.minio_files, message.status,
        ).where(
            message.conversation_id == conversation_id, message.delete_flag == "N",
        ).order_by(message.message_index, message.message_id)).mappings()
        records = {row["message_id"]: {**row, "units": []} for row in messages}
        if records:
            cards = session.execute(select(unit.message_id, unit.unit_type, unit.unit_content).where(
                unit.conversation_id == conversation_id, unit.message_id.in_(records), unit.delete_flag == "N",
                unit.unit_type == "nl2a",
            ).order_by(unit.unit_index, unit.unit_id)).mappings()
            for card in cards:
                records[card["message_id"]]["units"].append(dict(card))
        return {**as_dict(conversation), "message_records": list(records.values())}


def read_creator_message_units(message_id: int, conversation_id: int, user_id: str, tenant_id: str) -> list[dict]:
    message, unit = ConversationMessage, ConversationMessageUnit
    with get_db_session() as session:
        if _owned(session, conversation_id, user_id, tenant_id) is None:
            raise PermissionError("Conversation is not accessible")
        rows = session.scalars(select(unit).join(message, message.message_id == unit.message_id).where(
            message.message_id == message_id, message.conversation_id == conversation_id,
            message.created_by == user_id, message.message_role == "assistant", message.delete_flag == "N",
            unit.conversation_id == conversation_id, unit.delete_flag == "N",
        ).order_by(unit.unit_index, unit.unit_id))
        return [as_dict(row) for row in rows]
