# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Store first-turn receipts and recoverable preparation in the admission ledger."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import and_, or_, select
from sqlalchemy.dialects.postgresql import insert

from contracts.agentos import AgentRunReference, CompatibilityConversationRun
from contracts.conversation import MessageSource
from infrastructure.agent_context_inputs import strip_current_time_prefix
from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.rdb.agent_admission import (
    AdmissionRequestConflict,
    AdmissionScopeError,
    ConversationRunAdmission,
    conversation_claim_scope,
    conversation_request_fingerprint,
)
from infrastructure.rdb.agent_execution import RunIdentity, prevent_execution_start
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.conversation_admission_state import SavedUserTurn
from infrastructure.rdb.conversation_message_write import insert_conversation_message
from infrastructure.rdb.conversation_staging import _create_staged_conversation
from infrastructure.rdb.conversation_record import ConversationRecord
from infrastructure.rdb.conversation_state import tenant_membership_matches
from infrastructure.workbench_credentials import conversation_mount_scope, protect_workbench_config

FIRST_QUEUED = "first_queued"
FIRST_PREPARING = "first_preparing"
PREPARATION_LEASE = timedelta(seconds=90)
admission = ConversationRunAdmission


@dataclass(frozen=True)
class FirstTurnJob:
    payload: CompatibilityConversationRun
    actor: ServicePrincipal
    reference: AgentRunReference
    source: SavedUserTurn
    lease: str
    agent_id: int | None = None


def _scope(actor, key):
    return (
        admission.scope_sha256 == conversation_claim_scope(actor.user_id, actor.tenant_id, key),
        admission.created_by == actor.user_id,
        admission.tenant_id == actor.tenant_id,
        admission.delete_flag == "N",
    )


def _receipt(row):
    data = row.prepared_user_turn or {}
    return {
        "conversation_id": row.conversation_id,
        "run_id": row.run_id,
        "status": {
            FIRST_QUEUED: "queued", FIRST_PREPARING: "queued", "dispatching": "queued",
            "admitted": "admitted", "rejected": "failed",
        }.get(row.status, row.status),
        "opening_events": data.get("first_opening_events", []),
        "user_message_id": data.get("first_user_message_id") or data.get("source_user_message_id"),
        "error_code": data.get("first_error_code"),
        **({"configuration_saved": True} if data.get("configuration_saved") is True else {}),
    }


def read_submission(actor, key):
    with get_db_session() as session:
        if not tenant_membership_matches(session, actor.user_id, actor.tenant_id):
            raise AdmissionScopeError
        row = session.scalar(select(admission).where(*_scope(actor, key)))
        if row is None:
            return None
        owned = session.execute(select(ConversationRecord.conversation_title, ConversationRecord.title_version).where(
            ConversationRecord.conversation_id == row.conversation_id,
            ConversationRecord.created_by == actor.user_id, ConversationRecord.delete_flag == "N",
        )).one_or_none()
        if owned is None:
            return None
        return {**_receipt(row), "title": owned.conversation_title if owned.title_version > 0 else None}


def enqueue_first_turn(payload, request, actor, agent_id, title, selected_model_id=None, model_parameter_preferences=None):
    """Commit the first turn and return its question only for a new submission."""
    key = payload.idempotency_key
    user, tenant = actor.user_id, actor.tenant_id
    normalized = payload.model_dump(mode="json", exclude={"idempotency_key", "claimed_run_id"})
    fingerprint = conversation_request_fingerprint(normalized["request"])
    with get_db_session() as session:
        if not tenant_membership_matches(session, user, tenant):
            raise AdmissionScopeError
        acquired = session.scalar(insert(admission).values(
            scope_sha256=conversation_claim_scope(user, tenant, key), tenant_id=tenant,
            run_id=uuid4().hex, request_sha256=fingerprint, status=FIRST_QUEUED,
            created_by=user, updated_by=user, delete_flag="N",
        ).on_conflict_do_nothing(index_elements=[admission.scope_sha256]).returning(admission.run_id))
        row = session.scalar(select(admission).where(*_scope(actor, key)).with_for_update())
        if row is None:
            raise AdmissionScopeError
        if row.request_sha256 != fingerprint:
            raise AdmissionRequestConflict
        if acquired is None:
            return _receipt(row), None

        conversation_id = session.scalar(select(ConversationRecord.__table__.c.conversation_id.default.next_value()))
        mode = "planning" if request.enable_plan else "execution"
        initial_config = request.workbench.model_dump(mode="json") if request.workbench is not None else None
        _create_staged_conversation(
            title, user, agent_id=agent_id, chat_mode=mode,
            workbench_config=initial_config, knowledge_scope=None,
            selected_model_id=selected_model_id, model_parameter_preferences=model_parameter_preferences,
            reserved_conversation_id=conversation_id, db_session=session,
        )
        first_message = {
            "conversation_id": conversation_id, "message_idx": 0, "role": "user",
            "content": strip_current_time_prefix(request.query), "minio_files": request.minio_files,
        }
        if request.annotations is not None:
            first_message["annotations"] = [value.model_dump(mode="json") for value in request.annotations]
        message_id = insert_conversation_message(session, first_message, user)
        stored_payload = payload.model_dump(mode="json")
        if initial_config is not None:
            stored_payload["request"]["workbench"] = protect_workbench_config(
                initial_config, conversation_mount_scope(user, conversation_id),
            )
        row.conversation_id = conversation_id
        row.prepared_user_turn = {
            "first_payload": stored_payload,
            "first_user_message_id": message_id,
            "first_agent_id": agent_id,
        }
        return _receipt(row), first_message["content"]


def take_queued_turns(limit):
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with get_db_session() as session:
        statement = select(admission).where(
            admission.delete_flag == "N",
            or_(admission.status == FIRST_QUEUED, and_(
                admission.status == FIRST_PREPARING,
                admission.update_time <= now - PREPARATION_LEASE,
            )),
        ).order_by(admission.update_time, admission.scope_sha256).limit(limit).with_for_update(skip_locked=True)
        jobs = []
        for row in session.scalars(statement):
            data = row.prepared_user_turn
            lease = uuid4().hex
            row.prepared_user_turn = {**data, "first_lease": lease}
            row.status = FIRST_PREPARING
            row.update_time = now
            jobs.append(FirstTurnJob(
                CompatibilityConversationRun.model_validate(data["first_payload"]).model_copy(
                    update={"claimed_run_id": row.run_id},
                ),
                ServicePrincipal(row.created_by, row.tenant_id),
                AgentRunReference(conversation_id=row.conversation_id, run_id=row.run_id),
                SavedUserTurn(data["first_user_message_id"], 0, MessageSource.CHAT.value),
                lease, data.get("first_agent_id"),
            ))
        return jobs


def fail_queued_turn(job, error_code) -> bool:
    with get_db_session() as session:
        row = session.scalar(select(admission).where(
            *_scope(job.actor, job.payload.idempotency_key), admission.run_id == job.reference.run_id,
            admission.status == FIRST_PREPARING,
        ).with_for_update())
        if row is None or row.prepared_user_turn.get("first_lease") != job.lease:
            return False
        insert_conversation_message(session, {
            "conversation_id": job.reference.conversation_id, "message_idx": 1,
            "role": "assistant", "content": "",
        }, job.actor.user_id, status="failed")
        row.status = "rejected"
        row.prepared_user_turn = {
            "first_user_message_id": job.source.message_id, "first_error_code": error_code,
        }
        return True


def stop_queued_turn(actor: ServicePrincipal, target: str | int) -> str | None:
    """Cancel an owned first submission by run ID or legacy numeric conversation ID."""
    with get_db_session() as session:
        if not tenant_membership_matches(session, actor.user_id, actor.tenant_id):
            return None
        match = admission.conversation_id == target if isinstance(target, int) else admission.run_id == target
        owned = select(ConversationRecord.conversation_id).where(
            ConversationRecord.conversation_id == admission.conversation_id,
            ConversationRecord.created_by == actor.user_id, ConversationRecord.delete_flag == "N",
        ).exists()
        row = session.scalar(select(admission).where(
            match, owned, admission.created_by == actor.user_id,
            admission.tenant_id == actor.tenant_id, admission.delete_flag == "N",
            admission.status.in_((FIRST_QUEUED, FIRST_PREPARING, "dispatching")),
        ).with_for_update())
        if row is None:
            return None
        data = row.prepared_user_turn or {}
        staged = row.status == "dispatching"
        if staged:
            if not data.get("first_submission"):
                return None
            # Staging released the queue lease. Race the worker on the same
            # execution key; if it won, normal run cancellation takes over.
            identity = RunIdentity(actor.tenant_id, actor.user_id, row.conversation_id, row.run_id)
            if not prevent_execution_start(session, identity):
                return None
        insert_conversation_message(session, {
            "conversation_id": row.conversation_id, "message_idx": row.prepared_message_index or 1,
            "role": "assistant", "content": "",
        }, actor.user_id, status="stopped")
        row.status = "stopped"
        row.prepared_user_turn = {
            "first_user_message_id": data.get("first_user_message_id") or data["source_user_message_id"],
            **({"configuration_saved": True} if staged else {}),
        }
        row.prepared_message_index = None
        row.prepared_automation_context = None
        return row.run_id
