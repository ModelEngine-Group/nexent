# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Projection-owned queue for prepared conversation Memory completion."""

from dataclasses import dataclass
from datetime import timedelta, timezone
from uuid import uuid4
from typing import Any, Dict, List

from sqlalchemy import Column, Integer, String, TIMESTAMP, func, select, update
from sqlalchemy.dialects.postgresql import JSONB, insert

from contracts.conversation.messages import MessageSource
from infrastructure.rdb.base import SCHEMA, TableBase
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.agent_admission import ConversationRunAdmission
from infrastructure.rdb.agent_execution import AgentExecution
from infrastructure.rdb.conversation_record import ConversationMessage, ConversationMessageUnit, ConversationRecord
from infrastructure.rdb.conversation_state import tenant_membership_matches
from infrastructure.rdb.conversation_projection_receipt import ConversationProjectionReceipt

TURN_COMPLETED = "turn_completed"
FINAL_ANSWER = "final_answer"
_MAX_ATTEMPTS = 5
_LEASE = timedelta(minutes=5)


class MemoryCompletion(TableBase):
    __tablename__ = "conversation_memory_completion_t"
    __table_args__ = {"schema": SCHEMA}

    job_id = Column(String(48), primary_key=True)
    run_id = Column(String(32), nullable=False)
    job_type = Column(String(20), nullable=False)
    agent_id = Column(Integer, nullable=False)
    source_message_id = Column(Integer)
    attempts = Column(Integer, nullable=False, server_default="0")
    next_attempt_at = Column(TIMESTAMP(timezone=True), nullable=False, server_default=func.now())
    lease_token = Column(String(32))
    finished_at = Column(TIMESTAMP(timezone=True))
    selected_items = Column(JSONB(none_as_null=True))


@dataclass(frozen=True)
class MemoryJob:
    run_id: str
    job_type: str
    agent_id: int
    token: str
    attempts: int
    selected_items: list[str] | None
    source_message_id: int | None = None


@dataclass(frozen=True)
class MemorySource:
    tenant_id: str
    user_id: str
    conversation_id: int
    message_id: int
    answer: str
    query: str
    agent_version_no: int
    turn_time: str | None = None


def _job_id(run_id: str, job_type: str) -> str:
    return f"{run_id}:{job_type}"


def enqueue(session, run_id: str, agent_id: int, actor: str, status: str, answer: str, *,
            source_message_id: int | None = None) -> None:
    types = ([TURN_COMPLETED] if status == "completed" else []) + ([FINAL_ANSWER] if answer.strip() else [])
    if types:
        session.execute(insert(MemoryCompletion).values([
            {"job_id": _job_id(run_id, job_type), "run_id": run_id, "job_type": job_type, "agent_id": agent_id,
             "source_message_id": source_message_id, "created_by": actor, "updated_by": actor, "delete_flag": "N"}
            for job_type in types
        ]).on_conflict_do_nothing(index_elements=[MemoryCompletion.job_id]))


def claim() -> MemoryJob | None:
    queue = MemoryCompletion
    with get_db_session() as session:
        row = session.scalar(select(queue).where(
            queue.finished_at.is_(None), queue.delete_flag == "N", queue.next_attempt_at <= func.now(),
        ).order_by(queue.next_attempt_at, queue.job_id).limit(1).with_for_update(skip_locked=True))
        if row is None:
            return None
        if row.attempts >= _MAX_ATTEMPTS:
            row.finished_at = func.now()
            row.lease_token = None
            row.selected_items = None
            return None
        row.lease_token = uuid4().hex
        row.attempts += 1
        row.next_attempt_at = func.now() + _LEASE
        return MemoryJob(
            row.run_id, row.job_type, row.agent_id, row.lease_token, row.attempts, row.selected_items, row.source_message_id,
        )


def _leased(job):
    queue = MemoryCompletion
    return (
        queue.job_id == _job_id(job.run_id, job.job_type), queue.lease_token == job.token,
        queue.finished_at.is_(None), queue.delete_flag == "N", queue.next_attempt_at > func.now(),
    )


def _read_memory_context(session, run_id, conversation_id, assistant_id, user_id, tenant_id, agent_id, source):
    """Read only the prompt bound to this admitted assistant and Memory Agent."""
    admission = ConversationRunAdmission
    context = session.scalar(select(admission.prepared_user_turn).where(
        admission.run_id == run_id, admission.conversation_id == conversation_id,
        admission.prepared_assistant_id == assistant_id, admission.created_by == user_id,
        admission.tenant_id == tenant_id, admission.status == "admitted", admission.delete_flag == "N",
    ).limit(1))
    if (not isinstance(context, dict) or context.get("memory_agent_id") != agent_id):
        return {}
    if source == MessageSource.AUTOMATION.value and (
        context.get("background_run") is not True or context.get("source_user_message_source") != source
    ):
        return {}
    return context


def read_omitted_memory_query(session, run_id, conversation_id, assistant_id, user_id, tenant_id, agent_id, source):
    """Read the omitted prompt for projection without exposing unrelated admission fields."""
    context = _read_memory_context(session, run_id, conversation_id, assistant_id, user_id, tenant_id, agent_id, source)
    query = context.get("omitted_user_query")
    return query if isinstance(query, str) else None


def read_source(job: MemoryJob) -> MemorySource | None:
    receipt = ConversationProjectionReceipt
    message = ConversationMessage
    conversation = ConversationRecord
    execution = AgentExecution
    with get_db_session() as session:
        row = session.execute(select(
            receipt.tenant_id, receipt.created_by, message, execution.resource_versions,
            execution.create_time.label("run_created_at"),
        ).join(
            message, message.message_id == receipt.message_id,
        ).join(conversation, conversation.conversation_id == message.conversation_id).join(execution, (
            (execution.run_id == receipt.run_id) & (execution.conversation_id == conversation.conversation_id)
            & (execution.tenant_id == receipt.tenant_id) & (execution.created_by == receipt.created_by)
            & (execution.delete_flag == "N") & (execution.resource_versions["agent_id"].as_integer() == job.agent_id)
        )).where(
            receipt.run_id == job.run_id, receipt.delete_flag == "N",
            message.created_by == receipt.created_by, message.delete_flag == "N",
            message.message_role == "assistant",
            message.message_source.in_((MessageSource.CHAT.value, MessageSource.AUTOMATION.value)),
            conversation.created_by == receipt.created_by, conversation.delete_flag == "N",
            select(MemoryCompletion.run_id).where(*_leased(job)).exists(),
        )).one_or_none()
        if row is None or not tenant_membership_matches(session, row.created_by, row.tenant_id):
            return None
        assistant = row[2]
        if job.job_type == TURN_COMPLETED and assistant.status != "completed":
            return None
        context = _read_memory_context(
            session, job.run_id, assistant.conversation_id, assistant.message_id,
            row.created_by, row.tenant_id, job.agent_id, assistant.message_source,
        )
        omitted_query = context.get("omitted_user_query")
        if not isinstance(omitted_query, str):
            omitted_query = None
        prompt = select(message.message_content).where(
            message.conversation_id == assistant.conversation_id, message.created_by == row.created_by,
            message.message_index == assistant.message_index - 1, message.delete_flag == "N",
            message.message_role == "user", message.message_source == assistant.message_source,
        )
        if assistant.message_source == MessageSource.AUTOMATION.value:
            if job.source_message_id is None and omitted_query is None:
                return None
            prompt = prompt.where(message.message_id == job.source_message_id)
        query = omitted_query if omitted_query is not None else session.scalar(prompt.limit(1))
        if query is None:
            return None
        turn_time = context.get("memory_turn_time")
        if turn_time is None and row.run_created_at is not None:
            turn_time = row.run_created_at.replace(tzinfo=timezone.utc).isoformat(timespec="seconds")
        return MemorySource(
            row.tenant_id, row.created_by, assistant.conversation_id, assistant.message_id,
            assistant.message_content or "", query, row.resource_versions["agent_version_no"], turn_time,
        )


def checkpoint(job: MemoryJob, items: list[str]) -> bool:
    with get_db_session() as session:
        return bool(session.execute(update(MemoryCompletion).where(*_leased(job)).values(selected_items=items)).rowcount)


def settle(job: MemoryJob, *, retry: bool) -> bool:
    values = {"lease_token": None}
    if retry and job.attempts < _MAX_ATTEMPTS:
        values["next_attempt_at"] = func.now() + timedelta(seconds=15 * job.attempts)
    else:
        values.update(finished_at=func.now(), selected_items=None)
    with get_db_session() as session:
        return bool(session.execute(update(MemoryCompletion).where(*_leased(job)).values(**values)).rowcount)


def get_units_by_message(message_id: int) -> List[Dict[str, Any]]:
    """Query all completed units for a given assistant message.

    Returns a list of dicts with keys: unit_id, unit_type, unit_content,
    unit_index, message_id.  Used by the per-turn external memory supplement.
    """
    with get_db_session() as session:
        message_id = int(message_id)

        stmt = (
            select(
                ConversationMessageUnit.unit_id,
                ConversationMessageUnit.unit_type,
                ConversationMessageUnit.unit_content,
                ConversationMessageUnit.unit_index,
                ConversationMessageUnit.message_id,
            )
            .where(
                ConversationMessageUnit.message_id == message_id,
                ConversationMessageUnit.unit_status == "completed",
                ConversationMessageUnit.delete_flag == "N",
            )
            .order_by(ConversationMessageUnit.unit_index.asc())
        )
        results = session.execute(stmt).all()
        return [
            {
                "unit_id": r.unit_id,
                "unit_type": r.unit_type,
                "unit_content": r.unit_content,
                "unit_index": r.unit_index,
                "message_id": r.message_id,
            }
            for r in results
        ]
