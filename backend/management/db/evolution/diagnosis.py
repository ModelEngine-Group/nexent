# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Owner-scoped diagnosis snapshots and related offline tasks."""

from contextlib import contextmanager
from datetime import timedelta, timezone

from sqlalchemy import func, select

from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException
from infrastructure.rdb.client import get_db_session
from management.db.evolution.models import DiagnosisHistory, EvolutionTask
from management.db.evolution.repository import active, create, history as attempts, touch, utcnow


ACTIVE = ("queued", "running")


def _summary(report):
    return dict(report["counts"], findings=sum(len(item["findings"]) for item in report["items"]))


def save(request, report, user, tenant):
    summary = _summary(report)
    with get_db_session() as session:
        row = create(session, DiagnosisHistory, user, tenant, summary=summary, create_time=utcnow(), update_time=utcnow(),
                     snapshot=dict(request=request, report=report))
        return row.history_id, row.create_time.replace(tzinfo=timezone.utc)


def _mine(user, tenant):
    return active(DiagnosisHistory, tenant).where(DiagnosisHistory.created_by == user)


def _finish(row, report):
    touch(row, row.created_by, snapshot=dict(row.snapshot, report=report), summary=_summary(report))


def _fail(row):
    report = row.snapshot["report"]
    items = [dict(item, status="failed", missing=item["missing"] or ["analysis_failed"])
             for item in report["items"]]
    _finish(row, dict(report, job_status="failed", items=items, counts=dict(report["counts"], failed=len(items))))


def advance(history_id, user, tenant, *, processed=None, report=None):
    """Claim once, checkpoint one batch, or finalize. Never overwrite a terminal report."""
    with get_db_session() as session:
        row = session.scalar(_mine(user, tenant).where(DiagnosisHistory.history_id == history_id).with_for_update())
        if not row:
            return False
        current = row.snapshot["report"]
        status = current.get("job_status")
        if status not in ACTIVE:
            return False
        if processed is not None:
            if status != ("queued" if processed == 0 else "running"):
                return False
            touch(row, user, snapshot=dict(row.snapshot, report=dict(current, job_status="running", processed=processed)))
        elif report is not None:
            failed = report["counts"]["failed"] == len(report["items"])
            _finish(row, dict(report, job_status="failed" if failed else "completed"))
        else:
            _fail(row)
        return True


def _expire_stalled(session, user, tenant):
    # A killed management worker cannot record its failure. Never replay model calls on read.
    h = DiagnosisHistory
    stalled = _mine(user, tenant).where(
        h.update_time < utcnow() - timedelta(minutes=30),
        h.snapshot["report"]["job_status"].as_string().in_(ACTIVE),
    ).with_for_update(skip_locked=True)
    for row in session.scalars(stalled):
        _fail(row)
    session.flush()


def history(user, tenant, offset, limit, since, until, source, result):
    h = DiagnosisHistory
    query = _mine(user, tenant)
    if since:
        query = query.where(h.create_time >= since.astimezone(timezone.utc).replace(tzinfo=None))
    if until:
        query = query.where(h.create_time < until.astimezone(timezone.utc).replace(tzinfo=None))
    if source:
        count = {"reply": "replies", "execution": "executions", "evaluation": "cases"}[source]
        query = query.where(h.summary[count].as_integer() > 0)
    if result == "running":
        query = query.where(h.snapshot["report"]["job_status"].as_string().in_(ACTIVE))
    elif result:
        query = query.where(h.snapshot["report"]["items"].contains([{"status": result}]))
    with get_db_session() as session:
        _expire_stalled(session, user, tenant)
        total = session.scalar(select(func.count()).select_from(query.with_only_columns(h.history_id).subquery()))
        rows = session.scalars(query.order_by(h.create_time.desc(), h.history_id.desc()).offset(offset).limit(limit))
        return total, [dict(history_id=r.history_id, create_time=r.create_time.replace(tzinfo=timezone.utc),
                            summary=r.summary, snapshot=r.snapshot) for r in rows]


@contextmanager
def related(history_id, user, tenant):
    t = EvolutionTask
    query = active(t, tenant).where(t.created_by == user, t.kind == "offline",
                                    t.snapshot["diagnosis"]["history_id"].as_integer() == history_id)
    with get_db_session() as session:
        yield [(task, [c for _, c in attempts(session, task) if c])
                for task in session.scalars(query.order_by(t.task_id.desc()))]


def detail(history_id, user, tenant):
    with get_db_session() as session:
        _expire_stalled(session, user, tenant)
        row = session.scalar(_mine(user, tenant).where(DiagnosisHistory.history_id == history_id))
        if not row:
            raise AppException(ErrorCode.COMMON_RESOURCE_NOT_FOUND)
        return dict(row.snapshot, report=dict(row.snapshot["report"], history_id=history_id,
                                              create_time=row.create_time.replace(tzinfo=timezone.utc)))
