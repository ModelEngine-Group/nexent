# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Resolve a logical business reply by its persisted input and AgentOS run."""

import json

from sqlalchemy import select
from sqlalchemy.orm import aliased

from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException
from contracts.access.roles import has_any_role
from infrastructure.rdb.account_record import UserAccount, UserTenant
from infrastructure.rdb.agent_admission import ConversationRunAdmission
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.conversation_record import ConversationMessage, ConversationRecord
from infrastructure.rdb.trajectory.models import TrajectoryExecution
from management.db.conversation.reply import source_for


def actor_roles(session, user_id, tenant_id):
    roles = session.scalar(select(UserAccount.user_roles).join(
        UserTenant, UserTenant.user_id == UserAccount.user_id,
    ).where(
        UserAccount.user_id == user_id, UserAccount.delete_flag == "N",
        UserTenant.tenant_id == tenant_id, UserTenant.delete_flag == "N",
    ))
    if not roles:
        raise AppException(ErrorCode.COMMON_FORBIDDEN, "Inactive account", {"reason": "inactive_account"})
    return roles


def _eligible_admissions(user_id, tenant_id):
    m, c, a = ConversationMessage, ConversationRecord, ConversationRunAdmission
    return select(m, a.evolution_epoch).join(c, c.conversation_id == m.conversation_id).join(
        a, (a.prepared_assistant_id == m.message_id) & (a.run_id == m.source_run_id),
    ).where(
        c.created_by == user_id, c.delete_flag == "N", c.online_evolution_enabled.is_(True),
        a.created_by == user_id, a.tenant_id == tenant_id, a.conversation_id == c.conversation_id,
        a.delete_flag == "N", a.evolution_enabled_at_admission.is_(True), a.evolution_epoch == c.online_evolution_epoch,
        m.created_by == user_id, m.message_role == "assistant", m.status == "completed",
        m.delete_flag == "N", m.message_source == "CHAT", m.source_user_message_id.is_not(None),
    )


def eligible_source(user_id: str, tenant_id: str, *, run_id=None, trajectory_id=None) -> dict | None:
    stmt = _eligible_admissions(user_id, tenant_id)
    if trajectory_id:
        e = TrajectoryExecution
        stmt = stmt.join(e, (e.conversation_id == ConversationMessage.conversation_id) &
                         (e.source_run_id == ConversationMessage.source_run_id)).where(
            e.trajectory_id == trajectory_id, e.created_by == user_id, e.delete_flag == "N",
        )
    else:
        stmt = stmt.where(ConversationMessage.source_run_id == run_id)
    with get_db_session() as session:
        reply = session.scalar(stmt)
        return source_for(reply) if reply else None


def _admitted_reply(source, user_id, tenant_id):
    m = ConversationMessage
    return _eligible_admissions(user_id, tenant_id).where(
        m.conversation_id == source["conversation_id"], m.message_id == source["assistant_message_id"],
        m.reply_revision == source["reply_revision"],
    )


def admitted_epoch(session, source, user_id, tenant_id):
    row = session.execute(_admitted_reply(source, user_id, tenant_id).where(
        ConversationMessage.feedback_revision == source["feedback_revision"],
    )).first()
    return row.evolution_epoch if row else None


def admitted_feedback(session, source, user_id, tenant_id):
    """Serialize the decision to save with concurrent edits to this reply or its consent."""
    row = session.execute(_admitted_reply(source, user_id, tenant_id).with_for_update(
        of=(ConversationRecord, ConversationMessage),
    )).first()
    if row:
        reply, epoch = row
        return {"epoch": epoch, "source": source_for(reply), "opinion_flag": reply.opinion_flag,
                "comment": reply.opinion_comment}
    return None


def _missing():
    return AppException(ErrorCode.COMMON_RESOURCE_NOT_FOUND, "Reply not found", {"reason": "reply_not_found"})


def resolve_source(session, source, user_id, tenant_id, roles, *, lock=False) -> dict:
    """No matching by timestamp, message position or text, including pre-migration replies."""
    m, q, c, e = ConversationMessage, aliased(ConversationMessage), ConversationRecord, TrajectoryExecution
    stmt = select(m, q.message_content, q.minio_files, c.workbench_config_version, c.workbench_config, c.conversation_title).join(
        c, c.conversation_id == m.conversation_id,
    ).join(q, q.message_id == m.source_user_message_id).join(
        UserTenant, UserTenant.user_id == c.created_by,
    ).join(UserAccount, UserAccount.user_id == c.created_by).where(
        c.conversation_id == source["conversation_id"], c.delete_flag == "N",
        m.message_id == source["assistant_message_id"], m.created_by == c.created_by, m.delete_flag == "N",
        m.message_source == "CHAT", m.message_role == "assistant", m.status == "completed",
        q.message_role == "user", q.conversation_id == c.conversation_id, q.created_by == c.created_by,
        q.delete_flag == "N", UserTenant.tenant_id == tenant_id, UserTenant.delete_flag == "N",
        UserAccount.delete_flag == "N",
    )
    if not has_any_role(roles, {"SU", "OPS"}):
        stmt = stmt.where(c.created_by == user_id)
    if lock:
        stmt = stmt.with_for_update(of=m)
    row = session.execute(stmt).first()
    if not row:
        raise _missing()
    reply, question, files, wb_version, wb_config, title = row
    version = source_for(reply)
    if version != source:
        raise AppException(ErrorCode.AGENT_EVOLUTION_CONFLICT, "Reply or feedback changed",
                           {"reason": "source_changed"})
    if not reply.source_run_id:
        raise _missing()
    segments = session.execute(select(e.trajectory_id, e.agent_id, e.agent_version_no, e.started_at, e.status).where(
        e.conversation_id == reply.conversation_id, e.created_by == reply.created_by, e.delete_flag == "N",
        e.source_run_id == reply.source_run_id,
    ).order_by(e.turn_no)).all()
    if not segments or any(s.status in {"not_captured", "expired"} for s in segments):
        raise AppException(ErrorCode.AGENT_EVOLUTION_INVALID, "Trace unavailable", {"reason": "trace_unavailable"})
    first = segments[0]
    return {
        "source": version, "run_id": reply.source_run_id, "tenant_id": tenant_id, "user_id": reply.created_by,
        "conversation_title": title, "question": question, "answer": reply.message_content, "comment": reply.opinion_comment,
        "opinion_flag": reply.opinion_flag, "agent_id": first.agent_id, "agent_version_no": first.agent_version_no,
        "message_index": reply.message_index, "minio_files": json.loads(files) if isinstance(files, str) else files,
        "executions": [str(s.trajectory_id) for s in segments], "started_at": first.started_at,
        "workbench_config_version": wb_version, "workbench_config": wb_config,
    }


def resolve_execution(session, source, tenant_id):
    """Load exactly the indexed capture, including runs without a reply."""
    e, c = TrajectoryExecution, ConversationRecord
    record = session.execute(select(e, c.conversation_title).join(c, c.conversation_id == e.conversation_id).join(
        UserTenant, UserTenant.user_id == c.created_by,
    ).join(UserAccount, UserAccount.user_id == c.created_by).where(
        e.trajectory_id == source["trajectory_id"], e.conversation_id == source["conversation_id"],
        e.delete_flag == "N", e.created_by == c.created_by, c.delete_flag == "N",
        UserTenant.tenant_id == tenant_id, UserTenant.delete_flag == "N", UserAccount.delete_flag == "N",
    )).first()
    if not record:
        raise _missing()
    row, title = record
    if row.status in {"expired", "not_captured"}:
        raise _missing()
    return {
        "source": source, "run_id": row.source_run_id, "conversation_title": title, "tenant_id": tenant_id, "user_id": row.created_by, "agent_id": row.agent_id,
        "agent_version_no": row.agent_version_no, "executions": [str(row.trajectory_id)],
    }


def previous_turns(session, record):
    """Anchor solely on the authorized run. Standalone captures have no implied history."""
    from infrastructure.rdb.conversation_history import read_historical_context_in_session
    from nexent.monitor.local_content import local_content_value

    if not record.get("run_id"):
        return []
    m = ConversationMessage
    cid, owner = record["source"]["conversation_id"], record["user_id"]
    user_message = session.scalar(select(m.source_user_message_id).where(
        m.conversation_id == cid, m.source_run_id == record["run_id"], m.created_by == owner,
        m.message_role == "assistant", m.message_source == "CHAT", m.status == "completed", m.delete_flag == "N",
    ))
    if not user_message:
        return []
    history = read_historical_context_in_session(session, cid, user_message, owner)
    turns = (history or {}).get("conversation_turns", [])
    return [
        {key: local_content_value(turn[field], redact_json_strings=True)[:800]
         for key, field in (("question", "user_message"), ("answer", "assistant_final_answer"))}
        for turn in turns[-6:] if turn["assistant_message_id"] > 0
    ]
