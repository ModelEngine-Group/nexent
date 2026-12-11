# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Observed health of scoped Docker deployments, independent of publication state."""

from datetime import UTC, datetime, timedelta
from typing import ClassVar

from sqlalchemy import TIMESTAMP, Column, Integer, String, func, select
from sqlalchemy.dialects.postgresql import insert

from infrastructure.rdb.base import SCHEMA, TableBase
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.conversation_record import ConversationRecord


class HostedDeploymentHealth(TableBase):
    __tablename__ = "ag_hosted_health_t"
    __table_args__: ClassVar = {"schema": SCHEMA}

    deployment_id = Column(String(32), primary_key=True)
    tenant_id = Column(String(100), nullable=False)
    agent_id = Column(Integer, nullable=False)
    operation_id = Column(String(32), nullable=False)
    state = Column(String(16), nullable=False)
    checked_at = Column(TIMESTAMP(timezone=True))
    next_check_at = Column(TIMESTAMP(timezone=True))
    failures = Column(Integer, nullable=False)
    contract = Column(String(16))


def register_observation(db, command, actor):
    if command.action not in {"start", "prepare", "stop", "purge"}:
        return
    spec = command.deployment
    values = {"operation_id": command.operation_id, "state": "unknown", "checked_at": None,
              "next_check_at": None, "failures": 0, "updated_by": actor.user_id}
    result = db.execute(insert(HostedDeploymentHealth).values(
        **values, deployment_id=spec.deployment_id, tenant_id=actor.tenant_id, agent_id=spec.agent_id,
        created_by=actor.user_id, delete_flag="N",
    ).on_conflict_do_update(index_elements=[HostedDeploymentHealth.deployment_id],
        set_={**values, "update_time": func.now(), "delete_flag": "N"},
        where=(HostedDeploymentHealth.tenant_id == actor.tenant_id) & (HostedDeploymentHealth.agent_id == spec.agent_id)))
    if not result.rowcount:
        raise PermissionError("Deployment observation belongs to another owner")


def _record(row, state, *, schedule):
    now = datetime.now(UTC)
    row.failures = 0 if state != "unavailable" else row.failures + 1
    row.state, row.checked_at, row.updated_by = state, now, "runtime"
    if state == "ready":
        row.contract = "v1"
    # Only three failed automatic probes may trigger a recovery attempt. Explicit Start re-arms them.
    row.next_check_at = now + timedelta(seconds=60 * 2 ** row.failures) if schedule and row.failures < 3 else None


def complete_observation(db, operation, outcome):
    action = operation.command["action"]
    if action not in {"start", "prepare", "stop", "purge"}:
        return
    row = db.scalar(select(HostedDeploymentHealth).where(
        HostedDeploymentHealth.operation_id == operation.operation_id,
        HostedDeploymentHealth.tenant_id == operation.tenant_id).with_for_update())
    if row is None:
        return
    healthy = outcome == "succeeded" and action in {"start", "prepare"}
    _record(row, "ready" if healthy else "stopped" if outcome == "succeeded" else "unavailable", schedule=healthy)
    if outcome == "succeeded" and action == "purge":
        row.delete_flag = "Y"


def next_observation():
    from infrastructure.rdb.hosted_runtime import HostedRuntimeOperation

    with get_db_session() as db:
        pair = db.execute(select(HostedDeploymentHealth, HostedRuntimeOperation).join(
            HostedRuntimeOperation, HostedRuntimeOperation.operation_id == HostedDeploymentHealth.operation_id,
        ).where(HostedDeploymentHealth.next_check_at <= func.now(), HostedDeploymentHealth.delete_flag == "N",
                HostedRuntimeOperation.status == "succeeded").order_by(HostedDeploymentHealth.next_check_at)
            .limit(1).with_for_update(of=HostedDeploymentHealth, skip_locked=True)).first()
        if pair is None:
            return None
        observation, operation = pair
        observation.next_check_at = datetime.now(UTC) + timedelta(minutes=3)
        return operation.command, operation.created_by, operation.tenant_id


def observed(deployment_id, operation_id, state):
    with get_db_session() as db:
        row = db.scalar(select(HostedDeploymentHealth).where(
            HostedDeploymentHealth.deployment_id == deployment_id, HostedDeploymentHealth.operation_id == operation_id,
            HostedDeploymentHealth.delete_flag == "N").with_for_update())
        if row is not None:
            _record(row, state, schedule=True)


def deployment_health(tenant_id, agent_id, deployment_ids):
    from infrastructure.rdb.hosted_runtime import HostedSession

    with get_db_session() as db:
        rows = db.scalars(select(HostedDeploymentHealth).where(
            HostedDeploymentHealth.tenant_id == tenant_id, HostedDeploymentHealth.agent_id == agent_id,
            HostedDeploymentHealth.deployment_id.in_(deployment_ids), HostedDeploymentHealth.delete_flag == "N"))
        counts = dict(db.execute(select(HostedSession.deployment_id, func.count(HostedSession.conversation_id)).join(
            ConversationRecord, ConversationRecord.conversation_id == HostedSession.conversation_id,
        ).where(HostedSession.tenant_id == tenant_id, HostedSession.agent_id == agent_id,
                HostedSession.deployment_id.in_(deployment_ids), HostedSession.delete_flag == "N",
                ConversationRecord.delete_flag == "N").group_by(HostedSession.deployment_id)).all())
        return {row.deployment_id: {"health": row.state, "checked_at": row.checked_at.isoformat() if row.checked_at else None,
                                    "verified_contract_version": row.contract, "session_count": counts.get(row.deployment_id, 0)}
                for row in rows}
