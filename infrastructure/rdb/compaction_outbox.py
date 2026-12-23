# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Atomically queue confirmed chat compaction and hand it off to Ops."""

import logging
from datetime import datetime, timedelta, timezone
from uuid import NAMESPACE_URL, uuid5

from pydantic import ValidationError
from sqlalchemy import Integer, String, TIMESTAMP, UniqueConstraint, func, select
from sqlalchemy.dialects.postgresql import JSONB, insert
from sqlalchemy.orm import Mapped, mapped_column

from contracts.monitoring.events import MAX_LONG, stable_key
from contracts.monitoring.facts import CompactionFact
from infrastructure.rdb.base import SCHEMA, SimpleTableBase
from infrastructure.rdb.client import get_db_session


logger = logging.getLogger(__name__)
_MAX_ATTEMPTS = 8
_INITIAL_RETRY_SECONDS = 30
_MAX_RETRY_SECONDS = 900


class _InvalidCompactionIdentity(ValueError):
    """An outbox fact does not refer to the tenant and run that own the row."""


class CompactionOutbox(SimpleTableBase):
    __tablename__ = "ops_compaction_outbox_t"
    __table_args__ = (
        UniqueConstraint("tenant_id", "run_id", name="uq_ops_compaction_outbox_tenant_run"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, comment="Generated identifier for the queued record")
    tenant_id: Mapped[str] = mapped_column(String(100))
    run_id: Mapped[str] = mapped_column(String(128))
    payload: Mapped[dict] = mapped_column(JSONB)
    queued_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())
    attempt_count: Mapped[int] = mapped_column(
        Integer, server_default="0", comment="Delivery failures since enqueue or release for replay",
    )
    next_attempt_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), server_default=func.now(), comment="Earliest eligible delivery time",
    )
    quarantined_at: Mapped[datetime | None] = mapped_column(
        TIMESTAMP(timezone=True), comment="Time automatic delivery stopped pending operator release",
    )


def compaction_fact(turn, payload: dict, metrics: dict) -> CompactionFact | None:
    """Use trusted execution metadata and the canonical post-confirmation count."""
    scope = payload.get("ops_compaction_scope")
    compaction = metrics["compaction"]
    count = compaction["applied_count"]
    if not isinstance(scope, dict) or count is None:
        return None
    run_id = turn.reference.run_id
    if metrics["run_id"] != run_id or type(scope.get("agent_id")) is not int:
        return None
    estimates = compaction.get("latest") or {}
    before, after = estimates.get("before_tokens"), estimates.get("after_tokens")
    if not (count > 0 and type(before) is int and type(after) is int and 0 <= after < before <= MAX_LONG):
        before = after = None
    try:
        return CompactionFact(
            tenant_id=turn.tenant_id, fact_id=run_id, call_context_id=run_id, root_run_id=run_id,
            agent_id=scope["agent_id"], started_at=scope.get("execution_started_at"),
            record_revision=1, outcome="succeeded", applied_count=count, before_tokens=before, after_tokens=after,
        )
    except ValidationError:
        return None


def enqueue_compaction(session, fact: CompactionFact) -> None:
    model = CompactionOutbox
    session.execute(insert(model).values(
        tenant_id=fact.tenant_id, run_id=fact.fact_id, payload=fact.model_dump(mode="json", exclude_none=True),
    ).on_conflict_do_nothing(index_elements=[model.tenant_id, model.run_id]))


def dispatch_compaction(store, zone) -> bool:
    """Attempt one eligible delivery and retain its batch identity across retries."""
    model = CompactionOutbox
    with get_db_session() as session:
        row = session.scalar(select(model).where(
            model.quarantined_at.is_(None), model.next_attempt_at <= datetime.now(timezone.utc),
        ).order_by(
            model.next_attempt_at, model.queued_at, model.tenant_id, model.run_id,
        ).limit(1).with_for_update(skip_locked=True))
        if row is None:
            return False
        batch_id = uuid5(NAMESPACE_URL, stable_key("ops-compaction", row.tenant_id, row.run_id))
        try:
            fact = CompactionFact.model_validate(row.payload)
            if (fact.tenant_id, fact.fact_id) != (row.tenant_id, row.run_id):
                raise _InvalidCompactionIdentity("Compaction fact does not match the outbox record")
            payload = "[" + fact.model_dump_json(exclude_none=True) + "]"
            store.enqueue(batch_id, fact.tenant_id, fact.fact_kind, payload, [fact.statistic_day(zone)])
        except Exception as error:
            # The store owns its transaction. Keep the outbox row locked until the failure state commits.
            error_type = type(error).__name__
            row.attempt_count += 1
            attempts = row.attempt_count
            now = datetime.now(timezone.utc)
            quarantined = isinstance(error, (ValidationError, _InvalidCompactionIdentity)) or attempts >= _MAX_ATTEMPTS
            if quarantined:
                row.quarantined_at = now
            else:
                delay = min(_INITIAL_RETRY_SECONDS * 2 ** (attempts - 1), _MAX_RETRY_SECONDS)
                row.next_attempt_at = now + timedelta(seconds=delay)
        else:
            session.delete(row)
            return True

    if quarantined:
        logger.error("Compaction outbox record quarantined batch_id=%s attempts=%s error=%s",
                     batch_id, attempts, error_type)
    else:
        logger.warning("Compaction outbox delivery deferred batch_id=%s attempts=%s error=%s",
                       batch_id, attempts, error_type)
    return True
