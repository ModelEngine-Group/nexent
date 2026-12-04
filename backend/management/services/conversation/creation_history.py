# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""One history persistence path for all creator entrypoints."""

import json
import logging
from collections.abc import AsyncIterator
from contextlib import aclosing
from typing import Any

from contracts.agent import WorkbenchSessionConfig
from contracts.conversation import MessageRequest, MessageUnit
from management.services.conversation.runtime_output import is_runtime_event
from management.db.conversation.repository import get_conversation_history
from management.services.conversation.creator_targets import bind_creator_target
from management.services.conversation.service import (
    create_new_conversation,
    save_message,
    save_message_unit,
)

logger = logging.getLogger(__name__)
_CREATION_MODES = {"agent_create", "skill_create"}


def _file_object_names(files: Any) -> list[str]:
    if not isinstance(files, list):
        return []
    return [
        item if isinstance(item, str) else str(item.get("object_name") or "")
        for item in files
    ]


def create_creation_conversation(
    *, mode, query, workbench_config, agent_id, user_id, target, selected_model_id=None,
    model_parameter_preferences=None, retry_user_message_id=None, retry_message_index=None,
) -> int:
    """Allocate a Creator conversation without appending a turn."""
    if mode not in _CREATION_MODES:
        raise ValueError("Unsupported Workbench creation mode")
    if retry_user_message_id is not None or retry_message_index is not None:
        raise ValueError("Cannot retry without a creation conversation")
    normalized_config = None
    if workbench_config is not None:
        normalized_config = WorkbenchSessionConfig.model_validate(workbench_config).model_dump(mode="json")
        if normalized_config["mode"] != mode:
            raise ValueError("Invalid creation configuration")
    title = "新对话" if normalized_config is not None else (" ".join(query.split()) or "新对话")[:100]
    created = create_new_conversation(
        title=title, user_id=user_id, agent_id=agent_id, target=target, workbench_config=normalized_config,
        **({"selected_model_id": selected_model_id} if selected_model_id is not None else {}),
        **({"model_parameter_preferences": model_parameter_preferences} if model_parameter_preferences else {}),
    )
    return int(created["conversation_id"])


def prepare_creation_history(
    *,
    conversation_id: int | None,
    mode: str,
    query: str,
    minio_files: list[dict[str, Any]] | None,
    workbench_config: dict[str, Any] | None,
    agent_id: int | None,
    user_id: str,
    tenant_id: str,
    target: dict[str, Any] | None = None,
    model_parameter_preferences: dict[str, dict[str, Any]] | None = None,
    selected_model_id: int | None = None,
    retry_user_message_id: int | None = None,
    retry_message_index: int | None = None,
    message_receipt: dict[str, int | None] | None = None,
) -> tuple[int, int]:
    """Verify the owner and creation mode, then persist the current user turn."""
    if message_receipt is not None:
        message_receipt.clear()
    if mode not in _CREATION_MODES:
        raise ValueError("Unsupported Workbench creation mode")
    if conversation_id is None:
        resolved_id = create_creation_conversation(
            mode=mode, query=query, workbench_config=workbench_config, agent_id=agent_id, user_id=user_id,
            target=target, selected_model_id=selected_model_id, model_parameter_preferences=model_parameter_preferences,
            retry_user_message_id=retry_user_message_id, retry_message_index=retry_message_index,
        )
        next_index = 0
    else:
        history = get_conversation_history(conversation_id, user_id)
        stored_mode = (history.get("workbench_config") or {}).get("mode") if history else None
        if not history or history.get("agent_id") != agent_id or (stored_mode and stored_mode != mode):
            raise ValueError("Conversation is not an accessible creation session")
        if target is not None and history.get("target") != target:
            if retry_user_message_id is not None or retry_message_index is not None:
                raise ValueError("Cannot change a creation retry target")
            bind_creator_target(conversation_id, target, user_id, tenant_id)
        resolved_id = conversation_id
        if retry_user_message_id is not None or retry_message_index is not None:
            user_record = next(
                (
                    item for item in history["message_records"]
                    if item.get("role") == "user"
                    and (
                        item.get("message_id") == retry_user_message_id
                        if retry_user_message_id is not None
                        else item.get("message_index") == retry_message_index
                    )
                ),
                None,
            )
            if (
                user_record is None
                or (retry_message_index is not None and
                    user_record.get("message_index") != retry_message_index)
                or user_record.get("message_content") != query
                or _file_object_names(user_record.get("minio_files"))
                != _file_object_names(minio_files)
            ):
                raise ValueError("Invalid creation retry target")
            assistant_index = int(user_record["message_index"]) + 1
            if not any(
                item.get("role") == "assistant"
                and item.get("message_index") == assistant_index
                for item in history["message_records"]
            ):
                raise ValueError("Creation retry target has no assistant response")
            if message_receipt is not None:
                message_receipt["message_id"] = user_record.get("message_id")
            return resolved_id, assistant_index
        next_index = max(
            (int(item["message_index"]) for item in history["message_records"]),
            default=-1,
        ) + 1

    message_id = save_message(
        MessageRequest(
            conversation_id=resolved_id,
            message_idx=next_index,
            role="user",
            message=[MessageUnit(type="string", content=query)],
            minio_files=minio_files,
        ),
        user_id=user_id,
        tenant_id=tenant_id,
    )
    if message_receipt is not None:
        message_receipt["message_id"] = message_id
    return resolved_id, next_index + 1


async def persist_creation_stream(
    stream: AsyncIterator[str],
    *,
    conversation_id: int,
    assistant_index: int,
    user_id: str,
    tenant_id: str,
) -> AsyncIterator[str]:
    """Forward each SSE event unchanged and save a replayable assistant turn."""
    units: list[tuple[str, str]] = []
    status = "completed"
    try:
        async with aclosing(stream):
            async for event in stream:
                for line in event.splitlines():
                    if not line.startswith("data: "):
                        continue
                    try:
                        chunk = json.loads(line[6:])
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(chunk, dict) or not isinstance(chunk.get("type"), str):
                        continue
                    kind = chunk["type"]
                    raw_content = chunk.get("content")
                    content = (
                        raw_content
                        if isinstance(raw_content, str)
                        else json.dumps(raw_content, ensure_ascii=False)
                    )
                    if kind in {
                        "skill_body", "file_content", "skill_metadata", "agent_new_run",
                        "target_files", "model_attempt_control", "run_terminal", "done",
                    }:
                        content = json.dumps(chunk, ensure_ascii=False)
                    units.append((kind, content))
                    if kind == "error":
                        status = "failed"
                yield event
    except BaseException:
        status = "stopped"
        raise
    finally:
        try:
            message = MessageRequest(
                conversation_id=conversation_id,
                message_idx=assistant_index,
                role="assistant",
                message=[
                    MessageUnit(type=kind, content=content)
                    for kind, content in units
                ],
            )
            message_id = save_message(
                message,
                user_id=user_id,
                tenant_id=tenant_id,
                status=status,
            )
            for index, (kind, content) in enumerate(units):
                save_message_unit(
                    message_id=message_id,
                    conversation_id=conversation_id,
                    unit_index=index,
                    unit_type=kind,
                    unit_content=content,
                    user_id=user_id,
                )
        except Exception:
            logger.exception("Failed to persist Workbench creation transcript")
