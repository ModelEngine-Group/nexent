# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Durable AgentOS submission claims, scoped by the signed actor."""

import hashlib
import json
from dataclasses import dataclass
from datetime import timedelta
from typing import ClassVar
from uuid import uuid4

from sqlalchemy import Boolean, Column, Integer, String, func, select, text, update
from sqlalchemy.dialects.postgresql import JSONB, insert

from infrastructure.rdb.base import SCHEMA, TableBase
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.conversation_state import tenant_membership_matches


class ConversationRunAdmission(TableBase):
    __tablename__ = "conversation_run_admission_t"
    __table_args__: ClassVar = {"schema": SCHEMA}

    scope_sha256 = Column(String(64), primary_key=True, doc="Digest of the actor scope and idempotency key.")
    tenant_id = Column(String(100), nullable=False, doc="Tenant that owns this submission.")
    run_id = Column(String(32), nullable=False, doc="Server-issued run identifier, retained for authenticated legacy background calls.")
    request_sha256 = Column(String(64), nullable=False, doc="Digest of the normalized submitted request.")
    status = Column(String(30), nullable=False, server_default=text("'pending'"), doc="Admission outcome.")
    conversation_id = Column(Integer, doc="Conversation bound to the admitted run.")
    journal_available = Column(Boolean, nullable=False, server_default=text("false"), doc="Run output journal opened.")
    prepared_user_turn = Column(JSONB(none_as_null=True), doc="Pending turn settings and retained prompt scope for assistant-only Memory work.")
    prepared_message_index = Column(Integer, doc="Assistant message index while Management projection is outstanding.")
    prepared_assistant_id = Column(Integer, doc="Assistant message reserved by Management for the admitted run.")
    prepared_automation_context = Column(JSONB(none_as_null=True), doc="Authorized proposal settings for the pending run.")


class AdmissionScopeError(ValueError):
    """The signed actor cannot access this claim."""


class AdmissionRequestConflict(ValueError):
    """The actor reused a key with another request."""


@dataclass(frozen=True)
class AdmissionClaim:
    run_id: str
    status: str
    conversation_id: int | None
    journal_available: bool
    acquired: bool


def _digest(value) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(encoded.encode()).hexdigest()


def conversation_claim_scope(user_id: str, tenant_id: str, key: str, *, northbound: bool = False) -> str:
    namespace = "northbound-chat-v1" if northbound else "conversation-admission-v1"
    return _digest([namespace, tenant_id, user_id, key])


def conversation_request_fingerprint(request: dict) -> str:
    return _digest(request)


def _retire_northbound_claim(session, scope, user_id, tenant_id, ttl_seconds):
    """Free the key atomically with the next insert, retaining the old run for history."""
    row = ConversationRunAdmission
    expired = row.update_time <= func.now() - timedelta(seconds=ttl_seconds)
    # An admitted turn remains active until close_prepared_turn clears its index.
    # A stale, unstaged claim is fenced by run_id when staging takes the row lock.
    reusable = (
        ((row.status == "rejected") & row.conversation_id.is_(None))
        | (expired & row.status.in_(("pending", "admitted", "rejected")))
    )
    session.execute(update(row).where(
        row.scope_sha256 == scope, row.tenant_id == tenant_id, row.created_by == user_id,
        row.delete_flag == "N", row.prepared_message_index.is_(None), reusable,
    ).values(
        scope_sha256=_digest(["retired-northbound", uuid4().hex]), update_time=row.update_time,
    ).execution_options(synchronize_session=False))


def claim_conversation_run(
    scope: str, fingerprint: str, user_id: str, tenant_id: str, *, requested_run_id: str | None = None,
    retention_seconds: int | None = None,
) -> AdmissionClaim:
    admission = ConversationRunAdmission
    with get_db_session() as session:
        if not tenant_membership_matches(session, user_id, tenant_id):
            raise AdmissionScopeError
        if retention_seconds is not None:
            _retire_northbound_claim(session, scope, user_id, tenant_id, retention_seconds)
        run_id = session.scalar(
            insert(admission).values(
                scope_sha256=scope, tenant_id=tenant_id, run_id=requested_run_id or uuid4().hex, request_sha256=fingerprint,
                created_by=user_id, updated_by=user_id, delete_flag="N",
            ).on_conflict_do_nothing(index_elements=[admission.scope_sha256]).returning(admission.run_id)
        )
        if run_id is not None:
            return AdmissionClaim(run_id, "pending", None, False, True)

        existing = session.scalar(select(admission).where(admission.scope_sha256 == scope))
        if (
            existing is None or existing.delete_flag != "N"
            or existing.tenant_id != tenant_id or existing.created_by != user_id
        ):
            raise AdmissionScopeError
        if existing.request_sha256 != fingerprint or (requested_run_id is not None and existing.run_id != requested_run_id):
            raise AdmissionRequestConflict
        status = "pending" if existing.status == "dispatching" else existing.status
        if retention_seconds is not None and existing.prepared_message_index is not None:
            status = "pending"
        return AdmissionClaim(existing.run_id, status, existing.conversation_id, existing.journal_available, False)


def authorize_conversation_dispatch(
    scope: str, fingerprint: str, run_id: str, user_id: str, tenant_id: str, *, consume: bool = True,
) -> bool:
    """Validate a handoff, consuming it when the legacy Runtime owns admission."""
    admission = ConversationRunAdmission
    with get_db_session() as session:
        if not tenant_membership_matches(session, user_id, tenant_id):
            return False
        conditions = (
            admission.scope_sha256 == scope,
            admission.run_id == run_id,
            admission.request_sha256 == fingerprint,
            admission.created_by == user_id,
            admission.tenant_id == tenant_id,
            admission.status == "pending",
            admission.delete_flag == "N",
        )
        if not consume:
            return session.scalar(select(admission.scope_sha256).where(*conditions)) is not None
        result = session.execute(update(admission).where(*conditions).values(
            status="dispatching", updated_by=user_id, update_time=func.current_timestamp(),
        ))
        return result.rowcount == 1


def set_conversation_admission(
    scope: str, run_id: str, user_id: str, tenant_id: str, *,
    conversation_id: int | None, journal_available: bool,
) -> bool:
    """Record the first outcome of the matching pending claim."""
    admission = ConversationRunAdmission
    with get_db_session() as session:
        statement = update(admission).where(
            admission.scope_sha256 == scope,
            admission.run_id == run_id,
            admission.created_by == user_id,
            admission.tenant_id == tenant_id,
            admission.status.in_(("pending", "dispatching")),
            admission.delete_flag == "N",
        )
        if conversation_id is None:
            statement = statement.where(admission.prepared_message_index.is_(None))
        result = session.execute(
            statement.values(
                status="admitted" if conversation_id is not None else "rejected",
                conversation_id=conversation_id,
                journal_available=journal_available,
                updated_by=user_id,
                update_time=func.current_timestamp(),
            )
        )
        return result.rowcount == 1
