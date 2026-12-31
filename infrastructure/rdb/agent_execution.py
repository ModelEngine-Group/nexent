# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Runtime execution ledger and lease-based crash recovery."""

import json
from dataclasses import dataclass
from threading import Lock
from uuid import uuid4

from sqlalchemy import Boolean, Column, Integer, String, TIMESTAMP, and_, func, or_, select, text, tuple_, update
from sqlalchemy.dialects.postgresql import JSONB, insert

from contracts.errors.exceptions import AgentRunConcurrencyExceededError
from infrastructure.rdb.base import SCHEMA, TableBase
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.conversation_record import ConversationMessage, ConversationRecord
from infrastructure.rdb.conversation_state import tenant_membership_matches

OWNER_ID = uuid4().hex
LEASE_SECONDS = 60
LEASE_INTERVAL = text(f"interval '{LEASE_SECONDS} seconds'")
ACTIVE = ("starting", "running")
TERMINAL = ("completed", "failed", "stopped")
_MANAGEMENT_CREATOR_SCOPES = ("nl2agent_main", "nl2skill_main")
RUNTIME_CREATOR_RESOURCES = {"stream_protocol": "runtime_creator"}
_live_run_ids: set[str] = set()
_live_run_lock = Lock()


class AgentExecution(TableBase):
    __tablename__ = "agent_execution_t"
    __table_args__ = {"schema": SCHEMA}

    run_id = Column(String(32), primary_key=True)
    conversation_id = Column(Integer, nullable=False)
    tenant_id = Column(String(100), nullable=False)
    agent_scope = Column(String(100))
    owner_id = Column(String(32))
    lease_until = Column(TIMESTAMP(timezone=True))
    status = Column(String(16), nullable=False)
    cancellation_requested = Column(Boolean, nullable=False, server_default=text("false"))
    resource_versions = Column(JSONB, nullable=False, server_default=text("'{}'"))
    assistant_message_id = Column(Integer)
    journal_repair_pending = Column(Boolean, nullable=False, server_default=text("false"))


@dataclass(frozen=True)
class RunIdentity:
    tenant_id: str
    user_id: str
    conversation_id: int
    run_id: str


class ActiveExecutionError(Exception):
    """A conversation or execution ID already has an admitted run."""


def _scope(identity: RunIdentity):
    return (
        AgentExecution.run_id == identity.run_id,
        AgentExecution.conversation_id == identity.conversation_id,
        AgentExecution.tenant_id == identity.tenant_id,
        AgentExecution.created_by == identity.user_id,
        AgentExecution.delete_flag == "N",
    )


def _active():
    return (AgentExecution.status.in_(ACTIVE), AgentExecution.delete_flag == "N")


def _owned_conversation(session, conversation_id, user_id, tenant_id, *, lock=False):
    if not tenant_membership_matches(session, user_id, tenant_id):
        return False
    stmt = select(ConversationRecord.conversation_id).where(
        ConversationRecord.conversation_id == conversation_id, ConversationRecord.created_by == user_id,
        ConversationRecord.delete_flag == "N",
    )
    return session.scalar(stmt.with_for_update() if lock else stmt) is not None


def _insert_run(session, identity, **values):
    return session.scalar(insert(AgentExecution).values(
        run_id=identity.run_id, conversation_id=identity.conversation_id,
        tenant_id=identity.tenant_id, created_by=identity.user_id, updated_by=identity.user_id,
        delete_flag="N", **values,
    ).on_conflict_do_nothing(index_elements=[AgentExecution.run_id]).returning(AgentExecution.run_id))


def prevent_execution_start(session, identity: RunIdentity) -> bool:
    """Block a late begin_execution only if it has not claimed this exact run yet."""
    return _insert_run(session, identity, status="stopped", cancellation_requested=True) is not None


def begin_execution(
    identity: RunIdentity, *, agent_scope: str | None = None, agent_limit: int | None = None,
    resource_versions: dict | None = None,
) -> None:
    with get_db_session() as session:
        if agent_scope is not None:
            scope = json.dumps(("nexent:runtime:agentos-admission", identity.tenant_id, agent_scope))
            session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:scope, 0))"), {"scope": scope})
        if not _owned_conversation(session, identity.conversation_id, identity.user_id, identity.tenant_id, lock=True):
            raise PermissionError("Conversation is not accessible")
        if session.scalar(select(AgentExecution.run_id).where(
            AgentExecution.conversation_id == identity.conversation_id, *_active(),
        ).limit(1)) is not None:
            raise ActiveExecutionError
        if agent_scope is not None and agent_limit is not None:
            active_count = session.scalar(select(func.count()).select_from(AgentExecution).where(
                AgentExecution.tenant_id == identity.tenant_id, AgentExecution.agent_scope == agent_scope, *_active(),
            ))
            if active_count >= agent_limit:
                raise AgentRunConcurrencyExceededError("Agent has reached its concurrent run limit")
        resources = {"resource_versions": resource_versions} if resource_versions is not None else {}
        if _insert_run(
            session, identity, status="starting", owner_id=OWNER_ID, agent_scope=agent_scope,
            lease_until=func.clock_timestamp() + LEASE_INTERVAL, **resources,
        ) is None:
            raise ActiveExecutionError


def track_execution(identity: RunIdentity) -> None:
    with _live_run_lock:
        _live_run_ids.add(identity.run_id)


def untrack_execution(identity: RunIdentity) -> None:
    with _live_run_lock:
        _live_run_ids.discard(identity.run_id)


def _regular_run():
    return or_(AgentExecution.agent_scope.is_(None), AgentExecution.agent_scope.not_in(_MANAGEMENT_CREATOR_SCOPES))


def active_creator_owner(conversation_id: int, user_id: str, tenant_id: str) -> tuple[str, str] | None:
    """Locate one durable Creator generation. Ordinary Agent runs are never Creator commands."""
    with get_db_session() as session:
        if not _owned_conversation(session, conversation_id, user_id, tenant_id):
            raise PermissionError("Conversation is not accessible")
        row = session.execute(select(
            AgentExecution.run_id, AgentExecution.resource_versions.contains(RUNTIME_CREATOR_RESOURCES),
        ).where(
            AgentExecution.tenant_id == tenant_id, AgentExecution.created_by == user_id,
            AgentExecution.conversation_id == conversation_id, AgentExecution.agent_scope.in_(_MANAGEMENT_CREATOR_SCOPES),
            *_active(),
        )).one_or_none()
        if row is None:
            return None
        return ("runtime" if row[1] else "management", row[0])


def active_execution(conversation_id: int, user_id: str, tenant_id: str) -> str | None:
    with get_db_session() as session:
        if not _owned_conversation(session, conversation_id, user_id, tenant_id):
            raise PermissionError("Conversation is not accessible")
        return session.scalar(select(AgentExecution.run_id).where(
            AgentExecution.conversation_id == conversation_id, AgentExecution.created_by == user_id,
            AgentExecution.tenant_id == tenant_id, _regular_run(), *_active(),
        ).limit(1))


def find_owned_agent_execution(
    tenant_id: str, user_id: str, conversation_id: int, *, agent_scope: str, active_only: bool = False,
) -> tuple[str, str, str] | None:
    """Find the latest authorized execution for the caller's exact Agent scope."""
    with get_db_session() as session:
        if not _owned_conversation(session, conversation_id, user_id, tenant_id):
            raise PermissionError("Conversation is not accessible")
        query = select(AgentExecution.run_id, AgentExecution.status, AgentExecution.agent_scope).where(
            AgentExecution.conversation_id == conversation_id,
            AgentExecution.created_by == user_id,
            AgentExecution.tenant_id == tenant_id,
            AgentExecution.agent_scope == agent_scope,
            AgentExecution.delete_flag == "N",
        )
        if active_only:
            query = query.where(AgentExecution.status.in_(ACTIVE))
        row = session.execute(
            query.order_by(AgentExecution.create_time.desc(), AgentExecution.run_id.desc()).limit(1)
        ).one_or_none()
        return (row.run_id, row.status, row.agent_scope) if row else None


def _snapshot(row):
    return {
        "conversation_id": row.conversation_id,
        "status": row.status,
        "resource_versions": row.resource_versions,
        "assistant_message_id": row.assistant_message_id,
        "cancellation_requested": row.status in ACTIVE and row.cancellation_requested,
    }


def read_terminal_execution_for_message(conversation_id, assistant_message_id, user_id, tenant_id):
    """Resolve an unambiguous terminal execution of the latest legacy assistant."""
    execution, message = AgentExecution, ConversationMessage
    with get_db_session() as session:
        if not _owned_conversation(session, conversation_id, user_id, tenant_id):
            raise PermissionError("Conversation is not accessible")
        latest = select(message.message_id).where(
            message.conversation_id == conversation_id, message.delete_flag == "N",
        ).order_by(message.message_index.desc(), message.message_id.desc()).limit(1).correlate(None).scalar_subquery()
        active = select(execution.run_id).where(
            execution.conversation_id == conversation_id, *_active(),
        ).correlate(None).exists()
        rows = session.execute(select(execution, message.status).join(
            message, message.message_id == execution.assistant_message_id,
        ).where(
            execution.conversation_id == conversation_id, execution.tenant_id == tenant_id,
            execution.created_by == user_id, execution.delete_flag == "N", _regular_run(),
            message.message_id == assistant_message_id, message.message_id == latest,
            message.created_by == user_id, message.message_role == "assistant",
            message.streaming_owner.is_distinct_from("management"), ~active,
        ).limit(2)).all()
        if len(rows) != 1:
            return None
        run, status = rows[0]
        if run.status == status and status in TERMINAL:
            return run.run_id, _snapshot(run)
        return None


def read_execution(run_id, user_id, tenant_id, conversation_id=None, *, request_stop=False,
                   prevent_start=False) -> dict | None:
    runtime_scope = _regular_run()
    with get_db_session() as session:
        if conversation_id is None:
            conversation_id = session.scalar(select(AgentExecution.conversation_id).where(
                AgentExecution.run_id == run_id, AgentExecution.created_by == user_id,
                AgentExecution.tenant_id == tenant_id, AgentExecution.delete_flag == "N",
                runtime_scope,
            ))
            if conversation_id is None:
                return None
        identity = RunIdentity(tenant_id, user_id, conversation_id, run_id)
        if not _owned_conversation(session, identity.conversation_id, identity.user_id, identity.tenant_id,
                                   lock=request_stop):
            raise PermissionError("Conversation is not accessible")
        stmt = select(AgentExecution).where(*_scope(identity), runtime_scope)
        row = session.scalar(stmt.with_for_update() if request_stop else stmt)
        if row is None and prevent_start:
            prevent_execution_start(session, identity)
            row = session.scalar(stmt.with_for_update())
        if row is None:
            return None
        if request_stop and row.status in ACTIVE and not row.cancellation_requested:
            row.cancellation_requested = True
            row.updated_by = identity.user_id
        return _snapshot(row)


def _live_owner():
    return (AgentExecution.owner_id == OWNER_ID, AgentExecution.lease_until > func.clock_timestamp(), *_active())


def active_execution_leases(identities: tuple[RunIdentity, ...]) -> dict[RunIdentity, float]:
    """Return remaining leases for the exact runs still allowed to execute."""
    if not identities:
        return {}
    execution = AgentExecution
    conversation = ConversationRecord
    keys = [(run.tenant_id, run.user_id, run.conversation_id, run.run_id) for run in identities]
    columns = (execution.tenant_id, execution.created_by, execution.conversation_id, execution.run_id)
    now = func.clock_timestamp(type_=execution.lease_until.type)
    with get_db_session() as session:
        rows = session.execute(select(*columns, execution.lease_until, now).join(
            conversation, conversation.conversation_id == execution.conversation_id,
        ).where(
            tuple_(*columns).in_(keys), *_live_owner(), execution.cancellation_requested.is_(False),
            conversation.created_by == execution.created_by, conversation.delete_flag == "N",
        ))
        return {
            RunIdentity(tenant, user, conversation_id, run_id): (expiry - checked).total_seconds()
            for tenant, user, conversation_id, run_id, expiry, checked in rows
        }


def mark_running(identity: RunIdentity, resource_versions: dict) -> bool:
    with get_db_session() as session:
        return bool(session.execute(update(AgentExecution).where(
            *_scope(identity), *_live_owner(), AgentExecution.cancellation_requested.is_(False),
        ).values(status="running", resource_versions=resource_versions)).rowcount)


def bind_assistant_message(session, identity: RunIdentity, message_id: int) -> None:
    if not session.execute(update(AgentExecution).where(
        *_scope(identity), *_live_owner(), AgentExecution.assistant_message_id.is_(None),
    ).values(assistant_message_id=message_id)).rowcount:
        raise RuntimeError("AgentOS execution no longer owns the assistant projection")


def require_execution_assistant(session, identity: RunIdentity, message_id: int) -> None:
    owner = session.scalar(select(AgentExecution.run_id).where(
        *_scope(identity), *_live_owner(), AgentExecution.assistant_message_id == message_id,
    ).with_for_update())
    if owner is None:
        raise ValueError("Creator no longer owns the assistant projection")


def request_runtime_creator_stop(identity: RunIdentity) -> None:
    with get_db_session() as session:
        session.execute(update(AgentExecution).where(
            *_scope(identity), *_active(), AgentExecution.resource_versions.contains(RUNTIME_CREATOR_RESOURCES),
        ).values(cancellation_requested=True))


def finish_execution(identity: RunIdentity, status: str, *, repair_journal: bool = True) -> bool:
    try:
        with get_db_session() as session:
            result = session.execute(update(AgentExecution).where(*_scope(identity), *_live_owner()).values(
                status=status, lease_until=None, journal_repair_pending=repair_journal,
            ))
            return bool(result.rowcount)
    finally:
        untrack_execution(identity)


def renew_execution_leases() -> None:
    with _live_run_lock:
        run_ids = tuple(_live_run_ids)
    if run_ids:
        with get_db_session() as session:
            session.execute(update(AgentExecution).where(
                AgentExecution.run_id.in_(run_ids), *_live_owner(),
            ).values(lease_until=func.clock_timestamp() + LEASE_INTERVAL))


def _recover_row(session, row):
    status = "stopped" if row.cancellation_requested else "failed"
    if row.assistant_message_id is not None:
        message = session.scalar(select(ConversationMessage).where(
            ConversationMessage.message_id == row.assistant_message_id,
            ConversationMessage.conversation_id == row.conversation_id,
            ConversationMessage.created_by == row.created_by,
            ConversationMessage.message_role == "assistant",
            ConversationMessage.delete_flag == "N",
        ).with_for_update())
        if message is not None:
            if message.status in TERMINAL:
                status = message.status
            elif message.status == "streaming":
                message.status = status
    row.status = status
    row.lease_until = None
    row.journal_repair_pending = row.agent_scope not in _MANAGEMENT_CREATOR_SCOPES


def recover_stopped_execution(identity: RunIdentity) -> bool:
    """Finalize only the exact run whose protected Runtime owner has stopped."""
    with get_db_session() as session:
        row = session.scalar(select(AgentExecution).where(*_scope(identity), *_active()).with_for_update())
        if row is None:
            return False
        _recover_row(session, row)
        return True


def recover_management_creators() -> int:
    """Reap only expired legacy reservations, leaving Runtime creators and ordinary runs alone."""
    with get_db_session() as session:
        rows = session.scalars(select(AgentExecution).where(
            *_active(), AgentExecution.agent_scope.in_(_MANAGEMENT_CREATOR_SCOPES),
            ~AgentExecution.resource_versions.contains(RUNTIME_CREATOR_RESOURCES),
            AgentExecution.lease_until <= func.clock_timestamp(),
        ).with_for_update(skip_locked=True).limit(100)).all()
        for row in rows:
            _recover_row(session, row)
        return len(rows)


def _recoverable_on_fixed_replicas():
    # An expired lease alone must not allow a second run on an accessible conversation.
    deleted_conversation = select(ConversationRecord.conversation_id).where(
        ConversationRecord.conversation_id == AgentExecution.conversation_id,
        ConversationRecord.created_by == AgentExecution.created_by,
        ConversationRecord.delete_flag == "Y",
    ).exists()
    prepared_scope = or_(AgentExecution.agent_scope.startswith("agent:"),
                         AgentExecution.agent_scope == "workbench_main")
    return or_(
        AgentExecution.resource_versions.contains(RUNTIME_CREATOR_RESOURCES),
        and_(prepared_scope, deleted_conversation),
    )


def recover_expired_executions(*, offline_session=None, runtime_creator_only=False, fixed_replicas=False) -> int:
    """Recover expired leases, or all active rows while Runtime is fully stopped."""
    with get_db_session(offline_session) as session:
        query = select(AgentExecution).where(*_active())
        if runtime_creator_only:
            query = query.where(AgentExecution.resource_versions.contains(RUNTIME_CREATOR_RESOURCES))
        elif offline_session is None:
            # Online Runtime cannot reclaim a legacy Management Creator reservation.
            query = query.where(or_(_regular_run(), AgentExecution.resource_versions.contains(RUNTIME_CREATOR_RESOURCES)))
        if fixed_replicas:
            query = query.where(_recoverable_on_fixed_replicas())
        if offline_session is None:
            query = query.where(AgentExecution.lease_until <= func.clock_timestamp()).with_for_update(
                skip_locked=True,
            ).limit(100)
        else:
            query = query.with_for_update()
        rows = session.scalars(query).all()
        for row in rows:
            _recover_row(session, row)
        return len(rows)


def pending_journal_repairs() -> list[tuple[RunIdentity, str]]:
    with get_db_session() as session:
        rows = session.scalars(select(AgentExecution).where(
            AgentExecution.journal_repair_pending.is_(True), AgentExecution.delete_flag == "N",
        ).order_by(AgentExecution.update_time).limit(100)).all()
        return [(RunIdentity(row.tenant_id, row.created_by, row.conversation_id, row.run_id), row.status) for row in rows]


def mark_journal_repaired(identity: RunIdentity) -> None:
    with get_db_session() as session:
        session.execute(update(AgentExecution).where(*_scope(identity)).values(journal_repair_pending=False))
