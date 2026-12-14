# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Tenant-scoped persistence. Writers acquire the task lock before mutating its history."""

from contextlib import contextmanager
from datetime import datetime, timezone

from sqlalchemy import select

from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.orm import as_dict
from management.db.evolution.models import EvolutionAttempt, EvolutionCandidate, EvolutionTask
from management.db.models import AgentEvaluationCase, ToolInfo


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def active(model, tenant):
    return select(model).where(model.tenant_id == tenant, model.delete_flag == "N")


def create(session, model, user, tenant, **fields):
    obj = model(created_by=user, updated_by=user, tenant_id=tenant, delete_flag="N", **fields)
    session.add(obj)
    session.flush()
    return obj


def touch(obj, user, **changes):
    for field, value in changes.items():
        setattr(obj, field, value)
    obj.updated_by, obj.update_time = user, utcnow()


def task_query(session, tenant, task_id, *, lock=False):
    query = active(EvolutionTask, tenant).where(EvolutionTask.task_id == task_id)
    row = session.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise AppException(ErrorCode.COMMON_RESOURCE_NOT_FOUND)
    return row


def history(session, task):
    a, c = EvolutionAttempt, EvolutionCandidate
    return session.execute(
        select(a, c)
        .outerjoin(
            c, (a.attempt_id == c.attempt_id) & (c.tenant_id == task.tenant_id) & (c.delete_flag == "N")
        )
        .where(a.task_id == task.task_id, a.tenant_id == task.tenant_id, a.delete_flag == "N")
        .order_by(a.attempt_no)
    ).all()


@contextmanager
def locked(task_id, tenant):
    with get_db_session() as session:
        task = task_query(session, tenant, task_id, lock=True)
        yield session, task


def task_for_candidate(session, tenant, candidate_id, *, lock=False):
    aid = session.scalar(
        active(EvolutionCandidate, tenant)
        .with_only_columns(EvolutionCandidate.attempt_id)
        .where(EvolutionCandidate.candidate_id == candidate_id)
    )
    task_id = session.scalar(
        active(EvolutionAttempt, tenant)
        .with_only_columns(EvolutionAttempt.task_id)
        .where(EvolutionAttempt.attempt_id == aid)
    )
    return task_query(session, tenant, task_id, lock=lock)


def task_rows(session, tenant, agent_id=None, conversation_id=None, kind=None, status=None):
    t = EvolutionTask
    q = active(t, tenant)
    for column, value in (
        (t.agent_id, agent_id),
        (t.conversation_id, conversation_id),
        (t.kind, kind),
        (t.status, status),
    ):
        if value is not None:
            q = q.where(column == value)
    return session.scalars(q.order_by(t.task_id.desc()))


def published_source(tenant, agent_id, version_no):
    """An approved historical candidate may differ from the recommendation."""
    t, a, c = EvolutionTask, EvolutionAttempt, EvolutionCandidate
    query = (
        select(t.task_id, t.kind, t.created_by, t.agent_id, t.base_version, t.tenant_id, c.candidate_id)
        .select_from(c)
        .join(a, c.attempt_id == a.attempt_id)
        .join(t, a.task_id == t.task_id)
        .where(
            c.status == "PUBLISHED",
            c.published_version == version_no,
            c.approved_target.contains({"kind": "agent_version", "agent_id": agent_id}),
            c.tenant_id == tenant,
            a.tenant_id == tenant,
            t.tenant_id == tenant,
            c.delete_flag == "N",
            a.delete_flag == "N",
            t.delete_flag == "N",
        )
    )
    with get_db_session() as session:
        return session.execute(query).first()


def bound_tools(ids):
    if not ids:
        return {}
    with get_db_session() as session:
        rows = session.scalars(
            select(ToolInfo).where(
                ToolInfo.tool_id.in_(ids), ToolInfo.delete_flag == "N", ToolInfo.is_available.is_(True)
            )
        )
        return {row.tool_id: as_dict(row) for row in rows}


def report_inputs(tenant, evaluation_id):
    with get_db_session() as session:
        rows = session.scalars(
            active(AgentEvaluationCase, tenant).where(
                AgentEvaluationCase.agent_evaluation_id == evaluation_id
            )
        )
        return {row.evaluation_set_case_id: (row.inputs, row.label) for row in rows}


def is_cancelled(tenant, task_id):
    with get_db_session() as session:
        return task_query(session, tenant, task_id).status == "CANCELLED"
