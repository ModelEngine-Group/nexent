# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Storage for scoped inbound A2A tasks and messages."""

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import JSON, TIMESTAMP, Column, Integer, String, func

from infrastructure.rdb.base import SCHEMA, SimpleTableBase

A2A_TERMINAL_STATES = frozenset(("TASK_STATE_COMPLETED", "TASK_STATE_FAILED", "TASK_STATE_CANCELED"))


class A2ATask(SimpleTableBase):
    """
    A2A tasks for tracking requests.
    Task is the unit of work, not all requests need to create a task.
    """
    __tablename__ = "ag_a2a_task_t"
    __table_args__ = {"schema": SCHEMA}

    # Core identifiers (following A2A spec)
    id = Column(String(64), primary_key=True, doc="Task ID (A2A spec: taskId)")
    context_id = Column(
        String(64), doc="Context ID for grouping related tasks")

    # Endpoint and caller info
    endpoint_id = Column(String(64), nullable=False, doc="Endpoint ID")
    caller_user_id = Column(String(100), doc="User ID of the caller")
    caller_tenant_id = Column(String(100), doc="Tenant ID of the caller")

    # Request data
    raw_request = Column(JSON, doc="Original A2A request payload")

    # Task state (following A2A TaskState enum)
    task_state = Column(String(50), nullable=False, server_default="TASK_STATE_SUBMITTED",
                        doc="Task state: TASK_STATE_SUBMITTED, TASK_STATE_WORKING, TASK_STATE_COMPLETED, TASK_STATE_FAILED, TASK_STATE_CANCELED, TASK_STATE_INPUT_REQUIRED, TASK_STATE_REJECTED, TASK_STATE_AUTH_REQUIRED")
    state_timestamp = Column(TIMESTAMP(timezone=False),
                             doc="Task state last update timestamp")

    # Task result
    result_data = Column(JSON, doc="Task final result data")

    # Timestamps
    create_time = Column(TIMESTAMP(timezone=False),
                         server_default=func.now(), doc="Task creation timestamp")
    update_time = Column(TIMESTAMP(timezone=False), server_default=func.now(
    ), onupdate=func.now(), doc="Task last update timestamp")
    completed_at = Column(TIMESTAMP(timezone=False),
                          doc="Task completion timestamp")


class A2AMessage(SimpleTableBase):
    """
    A2A messages within tasks.
    Stores conversation history for multi-turn interactions.
    """
    __tablename__ = "ag_a2a_message_t"
    __table_args__ = {"schema": SCHEMA}

    # Core identifiers (following A2A spec)
    message_id = Column(String(64), primary_key=True,
                        doc="Message ID (A2A spec: messageId)")
    task_id = Column(String(64), nullable=True,
                     doc="Task ID this message belongs to (nullable for standalone/simple requests)")

    # Message attributes
    message_index = Column(Integer, nullable=False,
                           doc="Order of message in the conversation")
    role = Column(String(20), nullable=False,
                  doc="Message sender role: user or agent")

    # Message content (following A2A Part structure)
    parts = Column(JSON, nullable=False,
                   doc="Message parts following A2A Part structure")
    meta_data = Column(JSON, doc="Optional metadata")
    extensions = Column(JSON, doc="Extension URI list")

    # References to other tasks (optional)
    reference_task_ids = Column(
        JSON, doc="Referenced task IDs array for multi-turn scenarios")

    # Timestamp
    create_time = Column(TIMESTAMP(
        timezone=False), server_default=func.now(), doc="Message creation timestamp")


def _task_scope(task_id, endpoint_id, tenant_id, user_id):
    return (
        A2ATask.id == task_id, A2ATask.endpoint_id == endpoint_id,
        A2ATask.caller_tenant_id == tenant_id, A2ATask.caller_user_id == user_id,
    )


class A2ATaskUnavailableError(Exception):
    """The continued task does not exist in the caller's scope."""


class A2ATaskTerminalError(Exception):
    """The continued task already has its terminal result."""


def record_inbound_message(
    endpoint_id: str, tenant_id: str, user_id: str, parsed: dict, *, force_task: bool = False,
) -> tuple[str | None, str | None, bool]:
    """Save a task and its input message together, locking a continued task before appending."""
    from infrastructure.rdb.client import get_db_session

    message = parsed.get("message") or {}
    supplied_task = message.get("taskId")
    context_id = message.get("contextId")
    is_complex = bool(force_task or context_id or parsed.get("history") or supplied_task)
    parts = message.get("parts") or []
    if not parts and message.get("text"):
        parts = [{"text": message["text"]}]
    now = datetime.now(timezone.utc)
    with get_db_session() as session:
        if supplied_task:
            task = session.query(A2ATask).filter(
                *_task_scope(supplied_task, endpoint_id, tenant_id, user_id),
            ).with_for_update().first()
            if task is None:
                raise A2ATaskUnavailableError()
            if task.task_state in A2A_TERMINAL_STATES:
                raise A2ATaskTerminalError()
            task_id = task.id
            context_id = task.context_id or context_id or task_id
            task.context_id = context_id
            index = session.query(A2AMessage).filter(A2AMessage.task_id == task_id).count()
        elif is_complex:
            task_id = f"task_{uuid4().hex}"
            context_id = context_id or f"ctx_{uuid4().hex}"
            session.add(A2ATask(
                id=task_id, context_id=context_id, endpoint_id=endpoint_id, caller_user_id=user_id,
                caller_tenant_id=tenant_id, raw_request=parsed.get("raw_request", {}),
                task_state="TASK_STATE_SUBMITTED", state_timestamp=now, create_time=now, update_time=now,
            ))
            index = 0
        else:
            task_id = None
            context_id = f"ctx_{uuid4().hex}"
            last = session.query(func.max(A2AMessage.message_index)).filter(A2AMessage.task_id.is_(None)).scalar()
            index = 0 if last is None else last + 1
        session.add(A2AMessage(
            message_id=f"msg_{uuid4().hex}", task_id=task_id, message_index=index,
            role="ROLE_USER", parts=parts, meta_data={"endpoint_id": endpoint_id}, create_time=now,
        ))
    return task_id, context_id, is_complex


def load_task_view(task_id: str, endpoint_id: str, tenant_id: str, user_id: str) -> dict | None:
    """Read one exact task under the caller's endpoint, tenant and identity."""
    from infrastructure.agent_output.a2a import answer_artifact
    from infrastructure.rdb.client import get_db_session

    with get_db_session() as session:
        task = session.query(A2ATask).filter(*_task_scope(task_id, endpoint_id, tenant_id, user_id)).first()
        if task is None:
            return None
        updated = task.update_time or datetime.now(timezone.utc)
        if updated.tzinfo is None:
            updated = updated.replace(tzinfo=timezone.utc)
        timestamp = updated.isoformat().replace("+00:00", "Z")
        result = {"id": task.id, "contextId": task.context_id or task.id,
                  "status": {"state": task.task_state, "timestamp": timestamp}}
        message = (task.result_data or {}).get("message")
        if message and task.task_state == "TASK_STATE_COMPLETED":
            result["artifacts"] = [answer_artifact(str(message))]
        return result


def finish_task_in_session(session, task_id, endpoint_id, tenant_id, user_id, text, *, failed):
    """Save the terminal transition and its corresponding agent message together."""
    task = session.query(A2ATask).filter(
        *_task_scope(task_id, endpoint_id, tenant_id, user_id),
    ).with_for_update().first()
    if task is None:
        return False
    if task.task_state in A2A_TERMINAL_STATES:
        return True

    now = datetime.now(timezone.utc)
    task.task_state = "TASK_STATE_FAILED" if failed else "TASK_STATE_COMPLETED"
    task.result_data = {"error": text} if failed else {"message": text}
    task.state_timestamp = task.update_time = task.completed_at = now
    message_text = f"Error: {text}" if failed else text
    metadata = {"endpoint_id": endpoint_id}
    if failed:
        metadata["error"] = True
    message_index = session.query(A2AMessage).filter(A2AMessage.task_id == task_id).count()
    session.add(A2AMessage(
        message_id=f"msg_{uuid4().hex}",
        task_id=task_id,
        message_index=message_index,
        role="ROLE_AGENT",
        parts=[{"text": message_text, "mediaType": "text/plain"}] if message_text else [],
        meta_data=metadata,
        create_time=now,
    ))
    return True


def store_task_result(task_id, endpoint_id, tenant_id, user_id, text, *, failed) -> bool:
    from infrastructure.rdb.client import get_db_session

    with get_db_session() as session:
        if task_id is not None:
            return finish_task_in_session(session, task_id, endpoint_id, tenant_id, user_id, text, failed=failed)
        max_index = session.query(func.max(A2AMessage.message_index)).filter(A2AMessage.task_id.is_(None)).scalar()
        message_text = f"Error: {text}" if failed else text
        metadata = {"endpoint_id": endpoint_id}
        if failed:
            metadata["error"] = True
        session.add(A2AMessage(
            message_id=f"msg_{uuid4().hex}",
            message_index=0 if max_index is None else max_index + 1,
            role="ROLE_AGENT",
            parts=[{"text": message_text, "mediaType": "text/plain"}] if message_text else [],
            meta_data=metadata,
            create_time=datetime.now(timezone.utc),
        ))
        return True
