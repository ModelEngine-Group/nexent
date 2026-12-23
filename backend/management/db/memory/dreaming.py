# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Persistence, scheduling, and PostgreSQL locking for Dreaming runs."""

from __future__ import annotations

import hashlib
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
from time import monotonic
from typing import Any, Dict, Iterator, List, Optional

from sqlalchemy import delete, func, text
from sqlalchemy.exc import DBAPIError

from infrastructure.rdb.client import bound_ambient_session, get_db_session
from infrastructure.rdb.memory_timeline import lock_memory_timeline, memory_database_time
from management.db.models import (
    MemoryDreamingAudit,
    MemoryDreamingDecision,
    MemoryDreamingSchedule,
    MemoryLongTermVersion,
    MemoryUserConfig,
)
from nexent.scheduler import ScheduleMode, ScheduleRuleType
from contracts.agent.automation import ScheduleTrigger
from tools.automation.schedule import compute_next_fire_at


def advisory_lock_key(tenant_id: str, user_id: str, agent_id: str) -> int:
    digest = hashlib.sha256(f"{tenant_id}:{user_id}:{agent_id}".encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


@contextmanager
def try_scope_lock(tenant_id: str, user_id: str, agent_id: str) -> Iterator[bool]:
    """Hold a transaction-scoped advisory lock for the context lifetime."""
    with get_db_session() as session:
        acquired = bool(
            session.execute(
                text("SELECT pg_try_advisory_xact_lock(:lock_key)"),
                {"lock_key": advisory_lock_key(tenant_id, user_id, agent_id)},
            ).scalar()
        )
        try:
            yield acquired
            session.commit()
        except Exception:
            session.rollback()
            raise


def create_audit(
    tenant_id: str,
    user_id: str,
    agent_id: str,
    *,
    trigger_source: str = "manual",
    status: str = "running",
) -> int:
    with get_db_session() as session:
        row = MemoryDreamingAudit(
            tenant_id=tenant_id,
            user_id=user_id,
            agent_id=agent_id,
            trigger_source=trigger_source,
            status=status,
            current_phase=None if status == "queued" else "light",
        )
        session.add(row)
        session.commit()
        return int(row.run_id)


_UNSET = object()
_DREAMING_PARAMETER_TYPES = {
    "min_score": float,
    "min_recall_count": int,
    "min_unique_queries": int,
    "source_limit": int,
    "long_term_max_chars": int,
    "long_term_length_tolerance_percent": int,
    "summarization_max_attempts": int,
}


def _user_parameters(session, user_id: str) -> Dict[str, Any]:
    rows = session.query(MemoryUserConfig).filter(
        MemoryUserConfig.user_id == user_id,
        MemoryUserConfig.value_type == "single",
        MemoryUserConfig.config_key.in_(["DREAMING_" + key.upper() for key in _DREAMING_PARAMETER_TYPES]),
        MemoryUserConfig.delete_flag == "N",
    ).all()
    values = {row.config_key: row.config_value for row in rows}
    return {
        key: value_type(values["DREAMING_" + key.upper()])
        if values.get("DREAMING_" + key.upper()) is not None else None
        for key, value_type in _DREAMING_PARAMETER_TYPES.items()
    }


def _save_user_parameters(session, user_id: str, actor_user_id: str, parameters: Dict[str, Any]) -> None:
    for key, value in parameters.items():
        if value is _UNSET:
            continue
        config_key = "DREAMING_" + key.upper()
        row = session.query(MemoryUserConfig).filter(
            MemoryUserConfig.user_id == user_id,
            MemoryUserConfig.config_key == config_key,
            MemoryUserConfig.value_type == "single",
            MemoryUserConfig.delete_flag == "N",
        ).first()
        if row is None:
            row = MemoryUserConfig(user_id=user_id, config_key=config_key, value_type="single",
                                   created_by=actor_user_id)
            session.add(row)
        row.config_value = str(value) if value is not None else None
        row.updated_by = actor_user_id


def _schedule_to_dict(row: MemoryDreamingSchedule) -> Dict[str, Any]:
    return {
        "schedule_id": row.schedule_id,
        "agent_id": row.agent_id,
        "enabled": row.enabled,
        "rule_type": row.rule_type,
        "timezone": row.timezone,
        "start_at": row.start_at.isoformat() if row.start_at else None,
        "cron_expr": row.cron_expr,
        "interval_seconds": row.interval_seconds,
        "next_fire_at": (row.next_fire_at.replace(tzinfo=timezone.utc).isoformat() if row.next_fire_at else None),
        "last_fire_at": (row.last_fire_at.replace(tzinfo=timezone.utc).isoformat() if row.last_fire_at else None),
        "fire_count": row.fire_count,
    }


def get_schedule(tenant_id: str, user_id: str, agent_id: str) -> Optional[Dict[str, Any]]:
    with get_db_session() as session:
        row = (
            session.query(MemoryDreamingSchedule)
            .filter(
                MemoryDreamingSchedule.tenant_id == tenant_id,
                MemoryDreamingSchedule.user_id == user_id,
                MemoryDreamingSchedule.agent_id == agent_id,
                MemoryDreamingSchedule.delete_flag == "N",
            )
            .first()
        )
        return {**_schedule_to_dict(row), **_user_parameters(session, user_id)} if row else None


def upsert_schedule(
    tenant_id: str,
    user_id: str,
    agent_id: str,
    *,
    enabled: bool,
    rule_type: str,
    timezone_name: str,
    start_at: datetime,
    cron_expr: Optional[str],
    interval_seconds: Optional[int],
    next_fire_at: Optional[datetime],
    actor_user_id: str,
    min_score: Optional[float] = None,
    min_recall_count: Optional[int] = None,
    min_unique_queries: Optional[int] = None,
    source_limit: Optional[int] | object = _UNSET,
    long_term_max_chars: Optional[int] = None,
    long_term_length_tolerance_percent: Optional[int] | object = _UNSET,
    summarization_max_attempts: Optional[int] = None,
) -> Dict[str, Any]:
    with get_db_session() as session:
        row = (
            session.query(MemoryDreamingSchedule)
            .filter(
                MemoryDreamingSchedule.tenant_id == tenant_id,
                MemoryDreamingSchedule.user_id == user_id,
                MemoryDreamingSchedule.agent_id == agent_id,
            )
            .with_for_update()
            .first()
        )
        if row is not None and row.delete_flag == "Y":
            session.delete(row)
            session.flush()
            row = None
        if row is None:
            row = MemoryDreamingSchedule(
                tenant_id=tenant_id,
                user_id=user_id,
                agent_id=agent_id,
                created_by=actor_user_id,
            )
            session.add(row)
        row.enabled = enabled
        row.rule_type = rule_type
        row.timezone = timezone_name
        row.start_at = start_at
        row.cron_expr = cron_expr
        row.interval_seconds = interval_seconds
        row.next_fire_at = next_fire_at if enabled else None
        _save_user_parameters(session, user_id, actor_user_id, {
            "min_score": min_score,
            "min_recall_count": min_recall_count,
            "min_unique_queries": min_unique_queries,
            "source_limit": source_limit,
            "long_term_max_chars": long_term_max_chars,
            "long_term_length_tolerance_percent": long_term_length_tolerance_percent,
            "summarization_max_attempts": summarization_max_attempts,
        })
        row.updated_by = actor_user_id
        session.flush()
        return {**_schedule_to_dict(row), **_user_parameters(session, user_id)}


def get_thresholds(tenant_id: str, user_id: str, agent_id: str) -> Optional[Dict[str, Any]]:
    """Read user-level parameters shared by manual and scheduled Dreaming."""
    with get_db_session() as session:
        result = _user_parameters(session, user_id)
        return result if any(value is not None for value in result.values()) else None


def _next_schedule_fire(row: MemoryDreamingSchedule, after: datetime) -> Optional[datetime]:
    spec = ScheduleTrigger(
        mode=ScheduleMode.RECURRING,
        rule_type=ScheduleRuleType(row.rule_type),
        timezone=row.timezone,
        start_at=row.start_at,
        cron_expr=row.cron_expr,
        interval_seconds=row.interval_seconds,
    )
    value = compute_next_fire_at(spec, after.replace(tzinfo=timezone.utc), row.fire_count + 1)
    return value.astimezone(timezone.utc).replace(tzinfo=None) if value else None


def materialize_due_schedules(limit: int = 10) -> int:
    """Atomically enqueue due schedules and advance them exactly once."""
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    created = 0
    with get_db_session() as session:
        rows = (
            session.query(MemoryDreamingSchedule)
            .filter(
                MemoryDreamingSchedule.enabled.is_(True),
                MemoryDreamingSchedule.next_fire_at <= now,
                MemoryDreamingSchedule.delete_flag == "N",
            )
            .order_by(MemoryDreamingSchedule.next_fire_at.asc())
            .limit(limit)
            .with_for_update(skip_locked=True)
            .all()
        )
        for row in rows:
            scheduled_fire_at = row.next_fire_at
            active = (
                session.query(MemoryDreamingAudit.run_id)
                .filter(
                    MemoryDreamingAudit.tenant_id == row.tenant_id,
                    MemoryDreamingAudit.user_id == row.user_id,
                    MemoryDreamingAudit.agent_id == row.agent_id,
                    MemoryDreamingAudit.status.in_(("queued", "running")),
                    MemoryDreamingAudit.delete_flag == "N",
                )
                .first()
            )
            if active is None:
                session.add(
                    MemoryDreamingAudit(
                        tenant_id=row.tenant_id,
                        user_id=row.user_id,
                        agent_id=row.agent_id,
                        trigger_source="schedule",
                        status="queued",
                    )
                )
                created += 1
            row.last_fire_at = scheduled_fire_at
            row.fire_count += 1
            row.next_fire_at = _next_schedule_fire(row, now)
    return created


class DreamingCutoffBusy(TimeoutError):
    """The timeline lock could not be acquired within this job's budget."""


@contextmanager
def bounded_lock_wait(session, deadline: float):
    """Yield quickly on a contested row or advisory lock."""
    remaining_ms = int((deadline - monotonic()) * 1000)
    if remaining_ms <= 0:
        raise DreamingCutoffBusy
    try:
        session.execute(text("SELECT set_config('lock_timeout', :timeout, true)"),
                        {"timeout": f"{min(250, remaining_ms)}ms"})
        yield
    except DBAPIError as exc:
        if getattr(exc.orig, "pgcode", None) == "55P03":
            raise DreamingCutoffBusy from exc
        raise


def read_evidence_cutoff(tenant_id: str, user_id: str, *, deadline: float | None = None) -> datetime:
    """Wait briefly for earlier inserts to commit, then read the database clock."""
    from sqlalchemy import select

    with get_db_session() as session:
        with bounded_lock_wait(session, deadline) if deadline is not None else nullcontext():
            lock_memory_timeline(session, tenant_id, user_id)
            return session.scalar(select(memory_database_time()))


def requeue(run_id: int, *, retry_reason: str | None = None, retries: int = 6) -> str:
    """Yield the current lease, with bounded backoff for transient failures."""
    with get_db_session() as session:
        return session.execute(text("""
            UPDATE nexent.memory_dreaming_audit_t
            SET status = CASE WHEN :reason IS NOT NULL AND retry_count >= :retries THEN 'failed' ELSE 'queued' END,
                finished_at = CASE WHEN :reason IS NOT NULL AND retry_count >= :retries THEN now() END,
                retry_count = CASE WHEN :reason IS NULL THEN 0 ELSE retry_count + 1 END,
                available_at = now() + CASE WHEN :reason IS NULL THEN interval '0'
                    ELSE power(2, least(retry_count, 5)) * interval '1 second' END,
                reason = :reason
            WHERE run_id = :run_id AND delete_flag = 'N'
              AND (status = 'running' OR (status = 'failed' AND :reason IS NULL))
            RETURNING status
        """), {"run_id": run_id, "reason": retry_reason, "retries": retries}).scalar_one_or_none() or "skipped"


def read_run_state(run_id: int) -> tuple[str, dict | None, str | None] | None:
    with get_db_session() as session:
        row = session.query(MemoryDreamingAudit.status, MemoryDreamingAudit.draft, MemoryDreamingAudit.create_time).filter_by(
            run_id=run_id, delete_flag="N",
        ).first()
        return (row.status, row.draft, _utc_isoformat(row.create_time)) if row else None


def has_other_draft(tenant_id: str, user_id: str, agent_id: str, run_id: int) -> bool:
    with get_db_session() as session:
        return session.query(MemoryDreamingAudit.run_id).filter(
            MemoryDreamingAudit.tenant_id == tenant_id, MemoryDreamingAudit.user_id == user_id,
            MemoryDreamingAudit.agent_id == agent_id, MemoryDreamingAudit.run_id != run_id,
            MemoryDreamingAudit.delete_flag == "N", MemoryDreamingAudit.draft.isnot(None),
            MemoryDreamingAudit.status.in_(("queued", "running")),
        ).first() is not None


def lock_running_draft(run_id: int) -> bool:
    """Lock the draft's audit row in the caller's publication transaction."""
    with get_db_session() as session:
        return session.query(MemoryDreamingAudit.run_id).filter(
            MemoryDreamingAudit.run_id == run_id, MemoryDreamingAudit.status == "running",
            MemoryDreamingAudit.delete_flag == "N", MemoryDreamingAudit.draft.isnot(None),
        ).with_for_update().first() is not None


def read_draft_batches(run_id: int, stage: int, position: int, limit: int) -> list[dict]:
    with get_db_session() as session:
        return [dict(row) for row in session.execute(text("""
            SELECT position, content, evidence_ids FROM nexent.memory_dreaming_draft_batch_t
            WHERE run_id = :run_id AND stage = :stage AND position >= :position
            ORDER BY position LIMIT :limit
        """), {"run_id": run_id, "stage": stage, "position": position, "limit": limit}).mappings()]


def save_draft_batch(run_id: int, stage: int, position: int, content: str, evidence_ids: list[int]) -> bool:
    with get_db_session() as session:
        # Hold the audit lock through the batch write and progress update.
        # A deferred map batch may be saved after the run exhausts its retries.
        run = session.query(MemoryDreamingAudit.run_id).filter(
            MemoryDreamingAudit.run_id == run_id, MemoryDreamingAudit.delete_flag == "N",
            MemoryDreamingAudit.draft.isnot(None), MemoryDreamingAudit.status.in_(("running", "failed")),
        ).with_for_update().first()
        if run is None:
            return False
        result = session.execute(text("""
            INSERT INTO nexent.memory_dreaming_draft_batch_t (run_id, stage, position, content, evidence_ids)
            SELECT :run_id, :stage, :position, :content, CAST(:evidence_ids AS bigint[])
            WHERE NOT EXISTS (
                SELECT 1 FROM nexent.memory_dreaming_draft_batch_t
                WHERE run_id = :run_id AND stage = :stage AND position = :position
            )
        """), {"run_id": run_id, "stage": stage, "position": position,
               "content": content, "evidence_ids": evidence_ids})
        if result.rowcount == 0:
            raise RuntimeError("Dreaming draft batch already exists")
        return True


def clear_draft_batches(run_id: int):
    with get_db_session() as session:
        session.execute(text("DELETE FROM nexent.memory_dreaming_draft_batch_t WHERE run_id = :run_id"),
                        {"run_id": run_id})


def discard_draft(run_id: int, *, status: str, **values):
    with get_db_session() as session, bound_ambient_session(session):
        finish_audit(run_id, status=status, draft=None, **values)
        clear_draft_batches(run_id)


def mark_draft_promoted(run_id: int, memory_ids: list[int]) -> int:
    with get_db_session() as session:
        return session.query(MemoryDreamingDecision).filter(
            MemoryDreamingDecision.run_id == run_id,
            MemoryDreamingDecision.memory_id.in_(memory_ids),
        ).update({"event": "SELECT", "reason": "eligible"}, synchronize_session=False)


def read_evidence_checkpoint(
    tenant_id: str, user_id: str, agent_id: str,
) -> tuple[datetime | None, set[int]]:
    """Load the latest successful boundary and candidates awaiting processing."""
    with get_db_session() as session:
        audit = session.query(MemoryDreamingAudit).filter(
            MemoryDreamingAudit.tenant_id == tenant_id,
            MemoryDreamingAudit.user_id == user_id,
            MemoryDreamingAudit.agent_id == agent_id,
            MemoryDreamingAudit.delete_flag == "N",
            MemoryDreamingAudit.status == "completed",
            MemoryDreamingAudit.evidence_through.isnot(None),
        ).order_by(MemoryDreamingAudit.evidence_through.desc(), MemoryDreamingAudit.run_id.desc()).first()
        if audit is None:
            return None, set()
        pending = session.query(MemoryDreamingDecision.memory_id).filter(
            MemoryDreamingDecision.run_id == audit.run_id,
            MemoryDreamingDecision.reason == "processing_deferred",
            MemoryDreamingDecision.delete_flag == "N",
        ).all()
        return audit.evidence_through, {memory_id for (memory_id,) in pending}


def update_audit(run_id: int, values: Dict[str, Any]) -> bool:
    allowed = {
        "status",
        "current_phase",
        "finished_at",
        "evidence_through",
        "draft",
        "light_count",
        "rem_count",
        "promoted_count",
        "deferred_count",
        "published_version_id",
        "reason",
        "error",
    }
    with get_db_session() as session:
        decisions = values.get("decisions")
        row = session.query(MemoryDreamingAudit).filter(MemoryDreamingAudit.run_id == run_id).first()
        if row is None:
            return False
        if decisions is not None:
            session.query(MemoryDreamingDecision).filter(MemoryDreamingDecision.run_id == run_id).delete(
                synchronize_session=False
            )
            session.add_all(
                MemoryDreamingDecision(
                    run_id=run_id,
                    decision_order=decision_order,
                    memory_id=decision["memory_id"],
                    score=decision["score"],
                    noise=decision.get("noise", False),
                    signal_count=decision.get("signal_count", 0),
                    context_diversity=decision.get("context_diversity", 0),
                    evidence_ids=decision.get("evidence_ids", []),
                    event=decision["event"],
                    reason=decision["reason"],
                    archive_suggested=decision.get("archive_suggested", False),
                )
                for decision_order, decision in enumerate(decisions)
            )
        for key, value in values.items():
            if key in allowed:
                setattr(row, key, value)
        session.flush()
        return True


def finish_audit(run_id: int, *, status: str, **values: Any) -> bool:
    payload = {
        **values,
        "status": status,
        "finished_at": datetime.now(timezone.utc).replace(tzinfo=None),
    }
    if status != "failed":
        payload["current_phase"] = None
    return update_audit(run_id, payload)


def _utc_isoformat(value: Optional[datetime]) -> Optional[str]:
    """Serialize UTC values stored in timestamp-without-time-zone columns unambiguously."""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    else:
        value = value.astimezone(timezone.utc)
    return value.isoformat().replace("+00:00", "Z")


def list_audits(
    tenant_id: str,
    user_id: str,
    *,
    agent_id: Optional[str] = None,
    run_id: Optional[int] = None,
    limit: int = 100,
) -> List[Dict[str, Any]]:
    with get_db_session() as session:
        query = session.query(MemoryDreamingAudit).filter(
            MemoryDreamingAudit.tenant_id == tenant_id,
            MemoryDreamingAudit.user_id == user_id,
            MemoryDreamingAudit.delete_flag == "N",
        )
        if agent_id is not None:
            query = query.filter(MemoryDreamingAudit.agent_id == agent_id)
        if run_id is not None:
            query = query.filter(MemoryDreamingAudit.run_id == run_id)
        rows = query.order_by(MemoryDreamingAudit.run_id.desc()).limit(limit).all()
        run_ids = [row.run_id for row in rows]
        decision_rows = []
        if run_ids:
            decision_rows = (
                session.query(MemoryDreamingDecision)
                .filter(MemoryDreamingDecision.run_id.in_(run_ids))
                .order_by(
                    MemoryDreamingDecision.run_id,
                    MemoryDreamingDecision.decision_order,
                )
                .all()
            )
        decisions_by_run: Dict[int, List[Dict[str, Any]]] = {run_id: [] for run_id in run_ids}
        for decision in decision_rows:
            decisions_by_run[decision.run_id].append(
                {
                    "memory_id": decision.memory_id,
                    "score": decision.score,
                    "noise": decision.noise,
                    "signal_count": decision.signal_count,
                    "context_diversity": decision.context_diversity,
                    "evidence_ids": decision.evidence_ids,
                    "event": decision.event,
                    "reason": decision.reason,
                    "archive_suggested": decision.archive_suggested,
                }
            )
        return [
            {
                "run_id": row.run_id,
                "tenant_id": row.tenant_id,
                "user_id": row.user_id,
                "agent_id": row.agent_id,
                "trigger_source": row.trigger_source,
                "status": row.status,
                "current_phase": row.current_phase,
                "started_at": _utc_isoformat(row.started_at),
                "finished_at": _utc_isoformat(row.finished_at),
                "light_count": row.light_count,
                "rem_count": row.rem_count,
                "promoted_count": row.promoted_count,
                "deferred_count": row.deferred_count,
                "decisions": decisions_by_run[row.run_id],
                "published_version_id": row.published_version_id,
                "reason": row.reason,
                "error": row.error,
            }
            for row in rows
        ]


# ---------------------------------------------------------------------------
# Worker lease management
# ---------------------------------------------------------------------------


def claim_queued(owner_id: str, lease_seconds: float) -> Optional[Dict[str, Any]]:
    """Atomically claim the oldest queued audit row and set a lease.

    Uses FOR UPDATE SKIP LOCKED so concurrent workers never block each other.
    Returns the payload the executor needs (run_id, tenant_id, user_id,
    agent_id, trigger_source) or None when no row is available.
    """
    sql = text("""
        WITH candidate AS (
            SELECT queued.run_id
            FROM nexent.memory_dreaming_audit_t AS queued
            WHERE queued.status = 'queued'
              AND (queued.available_at IS NULL OR queued.available_at <= now())
              AND NOT EXISTS (
                  SELECT 1 FROM nexent.memory_dreaming_audit_t AS draft
                  WHERE draft.tenant_id = queued.tenant_id AND draft.user_id = queued.user_id
                    AND draft.agent_id = queued.agent_id AND draft.run_id <> queued.run_id
                    AND draft.status IN ('queued', 'running') AND draft.draft IS NOT NULL
                    AND draft.delete_flag = 'N'
              )
              AND queued.delete_flag = 'N'
              AND NOT EXISTS (
                  SELECT 1 FROM nexent.memory_dreaming_audit_t AS owned
                  WHERE owned.tenant_id = queued.tenant_id
                    AND owned.user_id = queued.user_id
                    AND owned.agent_id = queued.agent_id
                    AND owned.delete_flag = 'N'
                    AND owned.lock_owner IS NOT NULL
                    AND owned.lock_until > now()
              )
            ORDER BY COALESCE(queued.available_at, queued.started_at), queued.run_id
            LIMIT 1
            FOR UPDATE SKIP LOCKED
        )
        UPDATE nexent.memory_dreaming_audit_t AS audit
        SET lock_owner = :owner_id,
            lock_until = now() + (:lease_seconds * interval '1 second'),
            status = 'running',
            current_phase = 'light',
            update_time = now()
        FROM candidate
        WHERE audit.run_id = candidate.run_id
        RETURNING audit.run_id,
                  audit.tenant_id,
                  audit.user_id,
                  audit.agent_id,
                  audit.trigger_source
    """)
    with get_db_session() as session:
        row = session.execute(
            sql,
            {
                "owner_id": owner_id,
                "lease_seconds": lease_seconds,
            },
        ).fetchone()
        if row is None:
            return None
        return dict(row._mapping)


def renew_lease(run_id: int, owner_id: str, lease_seconds: float) -> bool:
    """Extend the lease only when the caller still owns it and it has not expired."""
    sql = text("""
        UPDATE nexent.memory_dreaming_audit_t
        SET lock_until = now() + (:lease_seconds * interval '1 second'),
            update_time = now()
        WHERE run_id = :run_id
          AND lock_owner = :owner_id
          AND lock_until > now()
          AND delete_flag = 'N'
        RETURNING run_id
    """)
    with get_db_session() as session:
        renewed = session.execute(
            sql,
            {
                "run_id": run_id,
                "owner_id": owner_id,
                "lease_seconds": lease_seconds,
            },
        ).scalar_one_or_none()
        return renewed is not None


def release_lease(run_id: int, owner_id: str) -> bool:
    """Clear the lease fields only when the caller owns the lock."""
    sql = text("""
        UPDATE nexent.memory_dreaming_audit_t
        SET lock_owner = NULL,
            lock_until = NULL,
            update_time = now()
        WHERE run_id = :run_id
          AND lock_owner = :owner_id
          AND delete_flag = 'N'
        RETURNING run_id
    """)
    with get_db_session() as session:
        released = session.execute(
            sql,
            {
                "run_id": run_id,
                "owner_id": owner_id,
            },
        ).scalar_one_or_none()
        return released is not None


def recover_stale(include_unexpired: bool = False) -> int:
    """Resume durable drafts and fail interrupted runs that have no draft."""
    lease_filter = "" if include_unexpired else "AND (lock_until IS NULL OR lock_until < now())"
    sql = text(
        """
        WITH stale AS (
            SELECT run_id FROM nexent.memory_dreaming_audit_t
            WHERE status = 'running' AND delete_flag = 'N'
              {lease_filter}
            FOR UPDATE SKIP LOCKED
        )
        UPDATE nexent.memory_dreaming_audit_t AS audit
        SET status = CASE WHEN draft IS NULL THEN 'failed' ELSE 'queued' END,
            available_at = now(),
            error = CASE WHEN draft IS NULL THEN 'Worker lost before saving a draft' END,
            lock_owner = NULL,
            lock_until = NULL,
            finished_at = CASE WHEN draft IS NULL THEN now() END,
            update_time = now()
        FROM stale
        WHERE audit.run_id = stale.run_id
    """.format(lease_filter=lease_filter)
    )
    with get_db_session() as session:
        result = session.execute(sql)
        return result.rowcount or 0


def delete_user_dreaming_history(tenant_id: str, user_id: str) -> None:
    """Remove Dreaming state while preserving and restoring manual memory."""
    with get_db_session() as session:
        session.query(MemoryDreamingSchedule).filter(
            MemoryDreamingSchedule.tenant_id == tenant_id,
            MemoryDreamingSchedule.user_id == user_id,
        ).delete(synchronize_session=False)
        runs = session.scalars(delete(MemoryDreamingAudit).where(
            MemoryDreamingAudit.tenant_id == tenant_id,
            MemoryDreamingAudit.user_id == user_id,
        ).returning(MemoryDreamingAudit.run_id)).all()
        if runs:
            # A separate statement sees any batch a worker committed while the audit deletion waited.
            session.execute(text("""
                DELETE FROM nexent.memory_dreaming_draft_batch_t WHERE run_id = ANY(:run_ids)
            """), {"run_ids": runs})
        versions = (
            session.query(MemoryLongTermVersion)
            .filter(
                MemoryLongTermVersion.tenant_id == tenant_id,
                MemoryLongTermVersion.scope == "user",
                MemoryLongTermVersion.subject_id == user_id,
                MemoryLongTermVersion.delete_flag == "N",
            )
            .with_for_update()
            .all()
        )
        active = next((version for version in versions if version.is_active), None)
        dreamed = [version for version in versions if version.source == "dreaming"]
        for version in dreamed:
            version.is_active = False
            version.delete_flag = "Y"
            version.updated_by = user_id
        if active in dreamed:
            session.flush()
            manual = max(
                (version for version in versions if version.source == "manual"),
                key=lambda version: version.version_no,
                default=None,
            )
            if manual is not None:
                manual.is_active = True
                manual.updated_by = user_id
