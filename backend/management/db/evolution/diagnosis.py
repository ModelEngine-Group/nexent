# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Owner-scoped diagnosis snapshots. The list never reads report bodies."""

from sqlalchemy import func, select

from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException
from infrastructure.rdb.client import get_db_session
from management.db.evolution.models import DiagnosisHistory
from management.db.evolution.repository import active, create


def save(request, report, user, tenant):
    summary = dict(report["counts"], findings=sum(len(item["findings"]) for item in report["items"]))
    with get_db_session() as session:
        row = create(session, DiagnosisHistory, user, tenant, summary=summary,
                     snapshot=dict(request=request, report=report))
        return row.history_id


def _mine(user, tenant):
    return active(DiagnosisHistory, tenant).where(DiagnosisHistory.created_by == user)


def history(user, tenant, offset, limit):
    h = DiagnosisHistory
    query = _mine(user, tenant).with_only_columns(h.history_id, h.create_time, h.summary)
    with get_db_session() as session:
        total = session.scalar(select(func.count()).select_from(query.subquery()))
        rows = session.execute(query.order_by(h.history_id.desc()).offset(offset).limit(limit))
        return dict(total=total, items=[dict(r._mapping) for r in rows])


def detail(history_id, user, tenant):
    with get_db_session() as session:
        row = session.scalar(_mine(user, tenant).where(DiagnosisHistory.history_id == history_id))
        if not row:
            raise AppException(ErrorCode.COMMON_RESOURCE_NOT_FOUND)
        return row.snapshot
