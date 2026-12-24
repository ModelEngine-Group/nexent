# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Publish the metrics unit once the assistant projection has committed."""

import json
import time

from sqlalchemy import select

from contracts.constants.environment import OPS_MONITORING_ENABLED
from contracts.conversation.messages import MessageSource
from contracts.conversation.metrics import AppliedCompaction, PENDING_TURN_METRICS, TURN_METRICS, TurnMetricsResponse
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.compaction_outbox import compaction_fact, enqueue_compaction
from infrastructure.rdb.conversation_projection_receipt import ConversationProjectionReceipt
from infrastructure.rdb.conversation_record import ConversationMessage, ConversationMessageUnit


def confirm_turn_metrics(payload, run_id, started_ns, stopped_ns, *, checkpoint_applied):
    """Choose the estimate matching the committed checkpoint and finalize timing."""
    data = TurnMetricsResponse.model_validate(payload)
    if data.run_id != run_id:
        raise ValueError("Turn metrics do not match the projected run")
    context = payload["context"]
    if checkpoint_applied:
        before = context.get("checkpoint_before_tokens")
        after = context.get("checkpoint_used_tokens")
        if type(before) is int and type(after) is int and 0 <= after < before:
            data.context.used_tokens = after
            data.compaction.applied_count = (data.compaction.applied_count or 0) + 1
            data.compaction.latest = AppliedCompaction(before_tokens=before, after_tokens=after)
        elif type(after) is int and after >= 0:
            data.context.used_tokens = after
            data.compaction.applied_count = (data.compaction.applied_count or 0) + 1
    if type(started_ns) is int and 0 < started_ns <= stopped_ns:
        data.server_e2e_ms = (stopped_ns - started_ns) // 1_000_000
    return data.model_dump(mode="json")


def read_turn_metrics(reference, user_id, tenant_id):
    unit, receipt = ConversationMessageUnit, ConversationProjectionReceipt
    with get_db_session() as session:
        message = ConversationMessage
        rows = session.execute(select(message.message_id, unit.unit_type, unit.unit_content).select_from(receipt).join(
            message, message.message_id == receipt.message_id,
        ).outerjoin(
            unit, (unit.message_id == message.message_id) & (unit.delete_flag == "N")
            & (unit.unit_status == "completed") & unit.unit_type.in_((TURN_METRICS, PENDING_TURN_METRICS)),
        ).where(
            receipt.run_id == reference.run_id, receipt.created_by == user_id, receipt.tenant_id == tenant_id,
            receipt.delete_flag == "N", message.conversation_id == reference.conversation_id,
            message.created_by == user_id, message.delete_flag == "N",
        )).all()
        for row in rows:
            if row.unit_type == TURN_METRICS:
                return {"assistant_message_id": row.message_id, "turn_metrics": json.loads(row.unit_content)}
        return True if rows and all(row.unit_type is None for row in rows) else None


def finalize_turn_metrics(turn):
    """Return the canonical message unit, including on a duplicate terminal delivery."""
    message_id = turn.assistant_message_id
    started_ns = getattr(turn, "metrics_started_ns", None)
    with get_db_session() as session:
        message = session.scalar(select(ConversationMessage).where(
            ConversationMessage.message_id == message_id,
            ConversationMessage.conversation_id == turn.reference.conversation_id,
            ConversationMessage.created_by == turn.user_id,
            ConversationMessage.delete_flag == "N",
            ConversationMessage.message_role == "assistant",
        ).with_for_update())
        if message is None or message.status == "streaming":
            return None
        unit = ConversationMessageUnit
        rows = session.scalars(select(unit).where(
            unit.message_id == message_id, unit.delete_flag == "N", unit.unit_status == "completed",
            unit.unit_type.in_((TURN_METRICS, PENDING_TURN_METRICS, "history_summary")),
        )).all()
        saved = next((row for row in rows if row.unit_type == TURN_METRICS), None)
        if saved is not None:
            return json.loads(saved.unit_content)
        pending = next((row for row in rows if row.unit_type == PENDING_TURN_METRICS), None)
        if pending is None:
            return None
        checkpoint_applied = any(row.unit_type == "history_summary" for row in rows)
        try:
            payload = json.loads(pending.unit_content)
            metrics = confirm_turn_metrics(
                payload, turn.reference.run_id, started_ns, time.time_ns(),
                checkpoint_applied=checkpoint_applied,
            )
        except ValueError:
            return None
        if OPS_MONITORING_ENABLED and turn.message_source == MessageSource.CHAT and message.status == "completed":
            fact = compaction_fact(turn, payload, metrics)
            if fact is not None:
                enqueue_compaction(session, fact)
        pending.unit_type = TURN_METRICS
        pending.unit_content = json.dumps(metrics, ensure_ascii=False)
        return metrics
