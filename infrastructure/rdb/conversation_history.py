# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Read authorized conversation history at a saved source or a reserved turn index."""

import json
from typing import Any

from contracts.constants.constants import HISTORY_SUMMARY_UNIT_TYPE
from contracts.conversation.messages import (
    HistoryItem,
    MESSAGE_ANNOTATIONS_UNIT_TYPE,
    format_annotations_for_llm,
    parse_message_annotation_unit,
)
from sqlalchemy import asc, desc, select

from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.conversation_projection import parse_history_summary_content
from infrastructure.rdb.conversation_record import (
    ConversationMessage,
    ConversationMessageUnit,
    ConversationRecord,
)
from infrastructure.rdb.conversation_state import tenant_membership_matches


def read_historical_context(
    conversation_id: int, current_user_message_id: int | None, user_id: str, tenant_id: str, *,
    before_message_index: int | None = None,
) -> dict[str, Any] | None:
    """Read one live conversation under the caller's tenant and user."""
    if not user_id or not tenant_id:
        return None
    with get_db_session() as session:
        if not tenant_membership_matches(session, user_id, tenant_id):
            return None
        return read_historical_context_in_session(
            session, conversation_id, current_user_message_id, user_id, before_message_index=before_message_index,
        )


def read_northbound_input_history(
    conversation_id: int, before_message_index: int, user_id: str, tenant_id: str,
) -> list[HistoryItem] | None:
    """Read the previous visible messages and attachment descriptors in one owned scope."""
    message, conversation = ConversationMessage, ConversationRecord
    with get_db_session() as session:
        if not tenant_membership_matches(session, user_id, tenant_id) or session.scalar(select(
            conversation.conversation_id,
        ).where(
            conversation.conversation_id == conversation_id, conversation.created_by == user_id,
            conversation.delete_flag == "N",
        )) is None:
            return None
        rows = session.execute(select(message.message_role, message.message_content, message.minio_files).where(
            message.conversation_id == conversation_id, message.delete_flag == "N",
            message.message_index < before_message_index,
        ).order_by(message.message_index, message.message_id)).all()
    history = []
    for row in rows:
        files = row.minio_files
        if isinstance(files, str):
            try:
                files = json.loads(files)
            except ValueError:
                files = None
        history.append(HistoryItem(
            role=row.message_role, content=row.message_content or "", minio_files=files if isinstance(files, list) else [],
        ))
    return history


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
                  annotations=None) -> dict[str, Any]:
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


def read_historical_context_in_session(
    session, conversation_id: int, current_user_message_id: int | None, user_id: str, *,
    before_message_index: int | None = None,
) -> dict[str, Any] | None:
    """Project the owner-scoped history after the latest valid checkpoint."""
    conversation_id = int(conversation_id)
    if (current_user_message_id is None) == (before_message_index is None):
        raise ValueError("Historical context requires one message boundary")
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
        payload = parse_history_summary_content(candidate.unit_content)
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
            ConversationMessage.status.in_(["completed", "stopped"]),
            ConversationMessage.delete_flag == "N",
            ConversationMessage.message_role.in_(["user", "assistant"]),
        )
        .order_by(asc(ConversationMessage.message_index), desc(ConversationMessage.message_id))
    ).all()

    # Fetch reply-annotation units for the historical user messages so the
    # model keeps seeing quoted excerpts on later turns while the stored
    # message_content stays clean.
    user_message_ids = [
        message.message_id
        for message in messages
        if message.message_role == "user"
    ]
    annotations_by_message: dict[int, Any] = {}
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

    turns: list[dict[str, Any]] = []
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
    snapshot = {"history_summary": summary_result, "conversation_turns": turns,
                "current_user_message_index": before_message_index}
    if messages and turns:
        previous = max(messages, key=lambda message: (message.message_index, message.message_id))
        if (previous.message_role == "assistant" and previous.status == "completed"
                and previous.message_id == turns[-1]["assistant_message_id"]):
            pending = session.scalar(select(ConversationMessageUnit.unit_id).where(
                ConversationMessageUnit.message_id == previous.message_id,
                ConversationMessageUnit.conversation_id == conversation_id,
                ConversationMessageUnit.unit_type == "history_summary_pending",
                ConversationMessageUnit.unit_status == "completed",
                ConversationMessageUnit.delete_flag == "N",
            ).limit(1))
            if pending is not None:
                snapshot["pending_history_summary_message_id"] = previous.message_id
    if summary_result and summary_result.get("display_in_next_turn") is True:
        intervening_user = session.scalar(select(ConversationMessage.message_id).where(
            ConversationMessage.conversation_id == conversation_id,
            ConversationMessage.message_role == "user",
            ConversationMessage.message_index > boundary_index,
            ConversationMessage.message_index < before_message_index,
            ConversationMessage.delete_flag == "N",
        ).limit(1))
        if intervening_user is None:
            snapshot["display_previous_summary"] = True
    return snapshot
