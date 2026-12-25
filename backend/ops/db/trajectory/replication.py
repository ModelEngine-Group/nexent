# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Durable, leased publication work derived from current PostgreSQL step revisions."""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import NAMESPACE_URL, uuid4, uuid5

from sqlalchemy import and_, case, delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert

from infrastructure.rdb.account_record import UserAccount, UserTenant
from infrastructure.rdb.conversation_record import ConversationRecord
from infrastructure.rdb.trajectory.models import TrajectoryExecution as Run
from infrastructure.rdb.trajectory.models import TrajectoryStep as Step
from infrastructure.rdb.trajectory.models import TrajectoryStepReplica as Replica
from infrastructure.trajectory_index import StepDocument, StepKey

from .catalog import _session
from .step_search import _ready

_BATCH = 16
_LEASE = timedelta(minutes=3)


@dataclass(frozen=True)
class Delivery:
    key: StepKey
    token: str
    removing: bool
    target: str
    indexed_at: datetime


def _searchable():
    return (
        Step.delete_flag == "N",
        Step.tool_name.is_not(None),
        Step.agent_id.is_not(None),
        Step.started_at.is_not(None),
    )


def _live():
    """Only project the original capture tenant while it still owns a published execution."""
    has_steps = (
        select(Step.step_id)
        .where(
            Step.tenant_id == UserTenant.tenant_id,
            Step.trajectory_id == Run.trajectory_id,
            *_searchable(),
        )
        .correlate(Run, UserTenant)
        .exists()
    )
    return (
        select(Run.trajectory_id, Run.indexed_at, UserTenant.tenant_id)
        .select_from(Run)
        .join(ConversationRecord, ConversationRecord.conversation_id == Run.conversation_id)
        .join(UserAccount, UserAccount.user_id == Run.created_by)
        .join(UserTenant, UserTenant.user_id == Run.created_by)
        .where(
            Run.delete_flag == "N",
            Run.turn_no > 0,
            _ready(func.now()),
            ConversationRecord.delete_flag == "N",
            ConversationRecord.created_by == Run.created_by,
            UserAccount.delete_flag == "N",
            UserTenant.delete_flag == "N",
            has_steps,
        )
        .subquery()
    )


def _match(live):
    return and_(
        Replica.tenant_id == live.c.tenant_id,
        Replica.trajectory_id == live.c.trajectory_id,
        Replica.source_indexed_at == live.c.indexed_at,
    )


def _available():
    return or_(Replica.retry_at.is_(None), Replica.retry_at <= func.now())


def _valid(live):
    return select(live.c.trajectory_id).where(_match(live)).correlate(Replica).exists()


def _receipt(job: Delivery):
    return insert(Replica).values(
        replica_id=job.key.revision,
        target_id=job.target,
        trajectory_id=job.key.trajectory_id,
        tenant_id=job.key.tenant_id,
        source_indexed_at=job.indexed_at,
        created_by="trajectory",
        updated_by="trajectory",
        delete_flag="N",
    )


def _revision(target, row):
    stamp = row.indexed_at.astimezone(UTC).isoformat()
    return str(uuid5(NAMESPACE_URL, f"nexent:steps:{target}:{row.tenant_id}:{row.trajectory_id}:{stamp}"))


def claim(target: str) -> Iterator[Delivery]:
    """Reserve each operation just before use. No transaction or lock spans a yield."""
    live = _live()
    with _session() as session:
        expired = session.execute(
            select(Replica.tenant_id, Replica.trajectory_id, Replica.replica_id, Replica.source_indexed_at)
            .outerjoin(live, _match(live))
            .where(Replica.target_id == target, live.c.trajectory_id.is_(None), _available())
            .order_by(Replica.source_indexed_at, Replica.replica_id)
            .limit(_BATCH)
        ).all()
        pending = session.execute(
            select(live)
            .outerjoin(Replica, and_(Replica.target_id == target, _match(live)))
            .where(Replica.confirmed_at.is_(None), _available())
            .order_by(live.c.indexed_at, live.c.trajectory_id)
            .limit(_BATCH)
        ).all()

    # Recheck the lease and original revision for each operation. Concurrent replicas
    # can discover the same work; only the winner receives the external write token.
    for row in expired:
        token = str(uuid4())
        with _session() as session:
            reserved = session.scalar(
                update(Replica)
                .where(Replica.replica_id == row.replica_id, _available(), ~_valid(live))
                .values(lease_token=token, retry_at=func.now() + _LEASE, confirmed_at=None)
                .returning(Replica.replica_id)
                .execution_options(synchronize_session=False)
            )
        if reserved:
            key = StepKey(row.tenant_id, row.trajectory_id, row.replica_id)
            yield Delivery(key, token, True, target, row.source_indexed_at)

    for row in pending:
        revision, token = _revision(target, row), str(uuid4())
        job = Delivery(StepKey(row.tenant_id, row.trajectory_id, revision), token, False, target, row.indexed_at)
        lease = {
            "lease_token": token,
            "retry_at": func.now() + _LEASE,
            "updated_by": "trajectory",
            "update_time": func.now(),
        }
        with _session() as session:
            reserved = session.scalar(
                _receipt(job)
                .values(**lease)
                .on_conflict_do_update(
                    index_elements=[Replica.replica_id],
                    set_=lease,
                    where=and_(Replica.confirmed_at.is_(None), _available()),
                )
                .returning(Replica.replica_id)
            )
        if reserved:
            yield job


def _owned(job):
    return and_(
        Replica.replica_id == job.key.revision,
        Replica.lease_token == job.token,
        Replica.retry_at > func.clock_timestamp(),
    )


def _reconcile_late_operation(session, job: Delivery):
    """A remote operation can outlive its lease and race the opposite operation."""
    valid = _valid(_live())
    pending = {"lease_token": None, "retry_at": None, "confirmed_at": None, "update_time": func.now()}
    # A stale deletion can undo a restored membership's publication. A stale write
    # can undo a completed deletion. Requeue only the opposite operation.
    result = session.execute(
        update(Replica)
        .where(Replica.replica_id == job.key.revision, valid if job.removing else ~valid)
        .values(**pending)
        .execution_options(synchronize_session=False)
    )
    if not job.removing and not result.rowcount:
        # The cleanup may already have removed its receipt. Preserve any newer live lease.
        session.execute(_receipt(job).on_conflict_do_nothing(index_elements=[Replica.replica_id]))


def release(job: Delivery):
    """Leave interrupted, empty or failed batches unconfirmed, with a bounded retry delay."""
    with _session() as session:
        result = session.execute(
            update(Replica)
            .where(_owned(job))
            .values(
                lease_token=None,
                confirmed_at=None,
                retry_at=func.now() + timedelta(seconds=10),
            )
            .execution_options(synchronize_session=False)
        )
        if not result.rowcount:
            _reconcile_late_operation(session, job)


def documents(job: Delivery) -> list[StepDocument]:
    """Reload scoped metadata, excluding invalidated jobs, bodies, actor IDs and filenames."""
    live = _live()
    query = (
        select(
            Step.step_id,
            Step.agent_id,
            Step.agent_version_no,
            Step.tool_name,
            Step.started_at,
            Step.dispatched,
            Step.step_status,
            Step.recovered_by.is_not(None).label("recovered"),
            Step.same_target,
            Step.parameters_changed,
            Step.result_changed,
        )
        .select_from(Step)
        .join(Replica, and_(Replica.tenant_id == Step.tenant_id, Replica.trajectory_id == Step.trajectory_id))
        .join(live, _match(live))
        .where(_owned(job), *_searchable())
    )
    with _session() as session:
        return [StepDocument(**row) for row in session.execute(query).mappings()]


def finish(job: Delivery):
    """Confirm only a live publication. Keep a tombstone when invalidated during a write."""
    with _session() as session:
        if job.removing:
            result = session.execute(delete(Replica).where(_owned(job)))
        else:
            result = session.execute(
                update(Replica)
                .where(_owned(job))
                .values(
                    lease_token=None,
                    retry_at=None,
                    confirmed_at=case((_valid(_live()), func.clock_timestamp()), else_=None),
                )
                .execution_options(synchronize_session=False)
            )
        if not result.rowcount:
            _reconcile_late_operation(session, job)
