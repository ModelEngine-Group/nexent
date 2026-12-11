# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Durable Runtime receipts and pinned hosted conversation identities."""

from typing import ClassVar
from uuid import uuid4

from sqlalchemy import (
    TIMESTAMP,
    Boolean,
    Column,
    Integer,
    String,
    func,
    or_,
    select,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import JSONB, insert

from infrastructure.rdb.base import SCHEMA, TableBase
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.hosted_health import complete_observation, register_observation


class HostedRuntimeOperation(TableBase):
    __tablename__ = "ag_hosted_runtime_operation_t"
    __table_args__: ClassVar = {"schema": SCHEMA}

    operation_id = Column(String(32), primary_key=True)
    tenant_id = Column(String(100), nullable=False)
    deployment_id = Column(String(32), nullable=False)
    command = Column(JSONB, nullable=False)
    status = Column(String(16), nullable=False)
    events = Column(JSONB, nullable=False)
    error = Column(String(80))
    terminal_status = Column(String(16))
    owner = Column(String(32))
    lease_until = Column(TIMESTAMP(timezone=True))
    stopping = Column(Boolean, nullable=False)


class HostedSession(TableBase):
    __tablename__ = "ag_hosted_session_t"
    __table_args__: ClassVar = {"schema": SCHEMA}

    conversation_id = Column(Integer, primary_key=True)
    tenant_id = Column(String(100), nullable=False)
    agent_id = Column(Integer, nullable=False)
    version_no = Column(Integer, nullable=False)
    deployment_id = Column(String(32), nullable=False)
    context_id = Column(String(32), nullable=False)
    pending_message_id = Column(String(32))
    remote_task_id = Column(String(256))


def read_pin(conversation_id, actor):
    with get_db_session() as db:
        row = db.get(HostedSession, conversation_id)
        if row is None:
            return None
        if (row.tenant_id, row.created_by) != (actor.tenant_id, actor.user_id) or row.delete_flag != "N":
            raise PermissionError("Hosted conversation is unavailable")
        return row.agent_id, row.version_no, row.deployment_id


def pin_session(conversation_id, actor, spec):
    with get_db_session() as db:
        db.execute(insert(HostedSession).values(
            conversation_id=conversation_id, tenant_id=actor.tenant_id, agent_id=spec.agent_id,
            version_no=spec.version_no, deployment_id=spec.deployment_id, context_id=uuid4().hex,
            created_by=actor.user_id, updated_by=actor.user_id,
        ).on_conflict_do_nothing(index_elements=[HostedSession.conversation_id]))
        row = db.get(HostedSession, conversation_id)
        if ((row.tenant_id, row.created_by, row.agent_id, row.version_no, row.deployment_id)
                != (actor.tenant_id, actor.user_id, spec.agent_id, spec.version_no, spec.deployment_id)
                or row.delete_flag != "N"):
            raise PermissionError("Hosted conversation no longer matches its pinned deployment")
        return row.context_id, row.pending_message_id, row.remote_task_id


def update_message(conversation_id, actor, expected, message_id, task_id):
    with get_db_session() as db:
        changed = db.execute(update(HostedSession).where(
            HostedSession.conversation_id == conversation_id, HostedSession.created_by == actor.user_id,
            HostedSession.tenant_id == actor.tenant_id, HostedSession.pending_message_id == expected,
            HostedSession.delete_flag == "N",
        ).values(pending_message_id=message_id, remote_task_id=task_id, updated_by=actor.user_id))
        if not changed.rowcount:
            raise RuntimeError("Hosted conversation is already occupied")


def _owned_operation(db, request, actor, *, lock=False):
    query = select(HostedRuntimeOperation).where(
        HostedRuntimeOperation.operation_id == request.operation_id, HostedRuntimeOperation.tenant_id == actor.tenant_id,
        HostedRuntimeOperation.created_by == actor.user_id, HostedRuntimeOperation.deployment_id == request.deployment.deployment_id,
        HostedRuntimeOperation.delete_flag == "N",
    )
    row = db.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise KeyError(request.operation_id)
    return row


def accept_operation(request, actor):
    command = request.model_dump(mode="json")
    with get_db_session() as db:
        created = db.execute(insert(HostedRuntimeOperation).values(
            operation_id=request.operation_id, tenant_id=actor.tenant_id, deployment_id=request.deployment.deployment_id,
            command=command, status="pending", events=[], stopping=False, created_by=actor.user_id, updated_by=actor.user_id,
        ).on_conflict_do_nothing(index_elements=[HostedRuntimeOperation.operation_id]))
        if created.rowcount:
            register_observation(db, request, actor)
        row = _owned_operation(db, request, actor, lock=True)
        if row.command != command:
            raise ValueError("Hosted operation content changed")


def read_operation(request, actor):
    with get_db_session() as db:
        row = _owned_operation(db, request, actor, lock=request.action == "test_stop")
        if request.action in {"test_stop", "test_events"} and row.command["action"] != "test":
            raise KeyError(request.operation_id)
        if request.action == "test_stop" and row.status in ("pending", "running"):
            row.stopping = True
        return {"operation_id": row.operation_id, "status": row.status, "error": row.error,
                "events": [e for e in row.events if e["seq"] > request.after_seq]}


def claim_operations(limit):
    owner = uuid4().hex
    with get_db_session() as db:
        rows = db.scalars(select(HostedRuntimeOperation).where(
            HostedRuntimeOperation.status.in_(("pending", "running")),
            or_(HostedRuntimeOperation.lease_until.is_(None), HostedRuntimeOperation.lease_until < func.now()),
        ).order_by(HostedRuntimeOperation.create_time).limit(limit).with_for_update(skip_locked=True)).all()
        result = []
        for row in rows:
            row.owner = owner
            row.status = "running"
            row.lease_until = func.now() + text("interval '150 seconds'")
            result.append((row.command, row.created_by, row.tenant_id, owner, row.terminal_status))
        return result


def touch_operation(operation_id, owner, *, status=None, error=None, event=None, terminal_status=None):
    with get_db_session() as db:
        row = db.scalar(select(HostedRuntimeOperation).where(
            HostedRuntimeOperation.operation_id == operation_id, HostedRuntimeOperation.owner == owner,
            HostedRuntimeOperation.status == "running",
        ).with_for_update())
        if row is None:
            raise RuntimeError("Hosted operation lease lost")
        row.lease_until = func.now() + text("interval '150 seconds'")
        if event:
            events = row.events
            if not any(e["seq"] == event["seq"] for e in events):
                if len(events) >= 1000 or sum(len(e.get("content", "")) for e in events) + len(event["content"]) > 1048576:
                    raise ValueError("Hosted test output exceeds the retained history limit")
                row.events = [*events, event]
        if terminal_status:
            row.terminal_status, row.error = terminal_status, error
        if status:
            complete_observation(db, row, status)
            row.status, row.error, row.lease_until = status, error, None
        return bool(row.stopping)


def live_deployment_reference(tenant_id, deployment_id):
    from infrastructure.rdb.conversation_record import ConversationRecord

    with get_db_session() as db:
        return db.scalar(select(HostedSession.conversation_id).join(
            ConversationRecord, ConversationRecord.conversation_id == HostedSession.conversation_id,
        ).where(ConversationRecord.delete_flag == "N",
            HostedSession.tenant_id == tenant_id, HostedSession.deployment_id == deployment_id,
            HostedSession.delete_flag == "N",
        ).limit(1)) is not None


def active_deployment_tasks(tenant_id, deployment_id):
    with get_db_session() as db:
        return db.scalar(select(HostedSession.conversation_id).where(
            HostedSession.tenant_id == tenant_id, HostedSession.deployment_id == deployment_id,
            HostedSession.pending_message_id.is_not(None), HostedSession.delete_flag == "N",
        ).limit(1)) is not None


def deployment_accepts_work(tenant_id, deployment_id):
    """A durable stop intent fences new instances before the Docker teardown starts."""
    with get_db_session() as db:
        command = db.scalar(select(HostedRuntimeOperation.command).where(
            HostedRuntimeOperation.tenant_id == tenant_id, HostedRuntimeOperation.deployment_id == deployment_id,
            HostedRuntimeOperation.command["action"].astext.in_(("prepare", "start", "stop", "purge")),
            HostedRuntimeOperation.delete_flag == "N",
        ).order_by(HostedRuntimeOperation.create_time.desc(), HostedRuntimeOperation.operation_id.desc()).limit(1))
        return command is not None and command["action"] not in {"stop", "purge"}


def active_instance_tasks(tenant_id, user_id, deployment_id, run_id):
    from infrastructure.rdb.agent_execution import AgentExecution

    with get_db_session() as db:
        pending = db.scalar(select(HostedSession.conversation_id).where(
            HostedSession.tenant_id == tenant_id, HostedSession.created_by == user_id,
            HostedSession.deployment_id == deployment_id, HostedSession.pending_message_id.is_not(None),
            HostedSession.delete_flag == "N",
        ).limit(1))
        if pending is not None:
            return True
        return db.scalar(select(AgentExecution.run_id).where(
            AgentExecution.tenant_id == tenant_id, AgentExecution.created_by == user_id,
            AgentExecution.run_id != run_id, AgentExecution.status.in_(("starting", "running")),
            AgentExecution.resource_versions["deployment_id"].astext == deployment_id,
            AgentExecution.delete_flag == "N",
        ).limit(1)) is not None


def worker_change(tenant_id, fn, *args, cache_digest=None, **kwargs):
    """Serialize node quota checks and volume/container ownership across Runtime replicas."""
    with get_db_session() as db:
        db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:scope, 0))"), {"scope": "hosted-worker:" + tenant_id})
        if cache_digest is not None:
            from infrastructure.rdb.hosted_agent_access import lock_hosted_image_digest

            lock_hosted_image_digest(db, cache_digest)
        return fn(*args, **kwargs)


def request_deployment_stop(tenant_id, deployment_id):
    from infrastructure.rdb.agent_execution import AgentExecution

    with get_db_session() as db:
        db.execute(update(AgentExecution).where(
            AgentExecution.tenant_id == tenant_id, AgentExecution.status.in_(("starting", "running")),
            AgentExecution.resource_versions["deployment_id"].astext == deployment_id,
            AgentExecution.delete_flag == "N",
        ).values(cancellation_requested=True))


def release_stopped_tasks(tenant_id, deployment_id):
    """A confirmed node-wide teardown establishes that local execution has ceased."""
    with get_db_session() as db:
        db.execute(update(HostedSession).where(
            HostedSession.tenant_id == tenant_id, HostedSession.deployment_id == deployment_id,
            HostedSession.pending_message_id.is_not(None),
        ).values(pending_message_id=None, remote_task_id=None, updated_by="runtime"))


def take_unconfirmed(limit):
    from infrastructure.rdb.agent_execution import AgentExecution

    with get_db_session() as db:
        rows = db.scalars(select(HostedSession).join(
            AgentExecution, AgentExecution.run_id == HostedSession.pending_message_id,
        ).where(
            AgentExecution.status.in_(("failed", "completed", "stopped")),
            HostedSession.delete_flag == "N",
        ).order_by(HostedSession.update_time).limit(limit).with_for_update(of=HostedSession, skip_locked=True)).all()
        result = []
        for row in rows:
            result.append((row.tenant_id, row.created_by, row.conversation_id, row.deployment_id,
                           row.context_id, row.pending_message_id, row.remote_task_id))
            row.update_time = func.now()
        return result
