# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Read existing trace keys and session positions under the target set lock."""

from sqlalchemy import func, select
from sqlalchemy.orm import aliased

from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException
from infrastructure.rdb.conversation_record import ConversationMessage
from management.db.evaluation.models import EvaluationSet, EvaluationSetCase


def target_cases(session, tenant_id: str, set_id: int, *, lock=False):
    from management.db.evaluation.sets import public_set

    target = select(EvaluationSet).where(
        public_set(),
        EvaluationSet.tenant_id == tenant_id, EvaluationSet.evaluation_set_id == set_id,
        EvaluationSet.delete_flag == "N",
    )
    record = session.scalar(target.with_for_update() if lock else target)
    if record is None:
        raise AppException(ErrorCode.COMMON_RESOURCE_NOT_FOUND, "Evaluation set not found")
    c = EvaluationSetCase
    rows = session.execute(select(c.source_ref, c.session_id, c.turn_order).where(
        c.tenant_id == tenant_id, c.evaluation_set_id == set_id, c.delete_flag == "N",
    )).all()
    return record, rows


def insert_reviewed(session, target, cases, start: int, user_id: str):
    records = [
        EvaluationSetCase(
            evaluation_set_id=target.evaluation_set_id, tenant_id=target.tenant_id, order_no=index,
            created_by=user_id, updated_by=user_id, **case,
        )
        for index, case in enumerate(cases, start=start)
    ]
    session.add_all(records)
    target.case_count = start + len(records)
    target.updated_by = user_id
    session.flush()
    return [case.evaluation_set_case_id for case in records]


def previous_turns(session, reply, limit=10):
    """Use the linked question as the boundary, even for a regenerated answer."""
    source = reply["source"]
    message, question = ConversationMessage, aliased(ConversationMessage)
    current = aliased(ConversationMessage)
    boundary = select(question.message_index).join_from(
        current, question, question.message_id == current.source_user_message_id,
    ).where(current.message_id == source["assistant_message_id"],
            current.conversation_id == source["conversation_id"],
            current.created_by == reply["user_id"]).scalar_subquery()
    # Only the end of the context can fit into a task input. Avoid loading unbounded message bodies.
    return session.execute(select(
        func.right(question.message_content, 12001), func.right(message.message_content, 12001),
    ).join_from(
        message, question, question.message_id == message.source_user_message_id,
    ).where(
        message.conversation_id == source["conversation_id"], message.created_by == reply["user_id"],
        message.delete_flag == "N", message.message_role == "assistant", message.message_source == "CHAT",
        message.status == "completed", message.message_index < boundary, message.source_run_id.is_not(None),
        question.conversation_id == message.conversation_id, question.created_by == message.created_by,
        question.delete_flag == "N", question.message_role == "user", question.message_index < boundary,
    ).order_by(message.message_index.desc(), message.message_id.desc()).limit(limit + 1)).all()
