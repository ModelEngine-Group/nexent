# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Outbox retry scheduling, tenant progress, and replay against transactional storage."""

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import JSON, Column, DateTime, Integer, String, create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

from infrastructure.monitoring.facts import CompactionFact
from infrastructure.rdb import compaction_outbox


START = datetime(2026, 12, 21, tzinfo=timezone.utc)
ZONE = ZoneInfo("UTC")


@pytest.fixture
def queue(mocker):
    base = declarative_base()

    class Row(base):
        __tablename__ = "outbox"
        tenant_id = Column(String, primary_key=True)
        run_id = Column(String, primary_key=True)
        payload = Column(JSON, nullable=False)
        queued_at = Column(DateTime(timezone=True), nullable=False)
        attempt_count = Column(Integer, nullable=False, default=0)
        next_attempt_at = Column(DateTime(timezone=True), nullable=False)
        quarantined_at = Column(DateTime(timezone=True))

    engine = create_engine("sqlite://")
    base.metadata.create_all(engine)
    sessions = sessionmaker(engine)
    mocker.patch.object(compaction_outbox, "CompactionOutbox", Row)
    mocker.patch.object(compaction_outbox, "get_db_session", sessions.begin)
    clock = mocker.patch.object(compaction_outbox, "datetime", wraps=datetime)
    clock.now.return_value = START
    with sessions.begin() as db:
        for offset, tenant in enumerate(("tenant-a", "tenant-b")):
            run = f"turn-{offset}"
            fact = CompactionFact(tenant_id=tenant, fact_id=run, call_context_id=run, root_run_id=run,
                                  agent_id=7, started_at=START, record_revision=1, outcome="succeeded", applied_count=1)
            db.add(Row(tenant_id=tenant, run_id=run, payload=fact.model_dump(mode="json"),
                       queued_at=START + timedelta(seconds=offset), next_attempt_at=START))
    try:
        yield sessions, Row, clock
    finally:
        engine.dispose()


def test_persistent_failure_backs_off_and_quarantines_without_blocking_another_tenant(queue, mocker, caplog):
    sessions, row_model, clock = queue
    store = mocker.Mock()

    def enqueue(_batch_id, tenant, *_args):
        if tenant == "tenant-a":
            raise RuntimeError("private storage details")

    store.enqueue.side_effect = enqueue
    assert compaction_outbox.dispatch_compaction(store, ZONE)
    assert compaction_outbox.dispatch_compaction(store, ZONE)
    with sessions() as db:
        failed = db.get(row_model, ("tenant-a", "turn-0"))
        assert failed.attempt_count == 1
        assert failed.next_attempt_at.replace(tzinfo=timezone.utc) == START + timedelta(seconds=30)
        assert db.get(row_model, ("tenant-b", "turn-1")) is None
    assert not compaction_outbox.dispatch_compaction(store, ZONE)

    schedule = START
    for delay in (30, 60, 120, 240, 480, 900, 900):
        schedule += timedelta(seconds=delay)
        clock.now.return_value = schedule - timedelta(seconds=1)
        assert not compaction_outbox.dispatch_compaction(store, ZONE)
        clock.now.return_value = schedule
        assert compaction_outbox.dispatch_compaction(store, ZONE)
    assert not compaction_outbox.dispatch_compaction(store, ZONE)

    with sessions.begin() as db:
        failed = db.get(row_model, ("tenant-a", "turn-0"))
        assert failed.attempt_count == 8
        assert failed.quarantined_at.replace(tzinfo=timezone.utc) == schedule
        failed.attempt_count = 0
        failed.next_attempt_at = schedule
        failed.quarantined_at = None

    store.enqueue.side_effect = None
    assert compaction_outbox.dispatch_compaction(store, ZONE)
    assert not compaction_outbox.dispatch_compaction(store, ZONE)
    attempts = [call.args[:2] for call in store.enqueue.call_args_list]
    batch_a, tenant_a = attempts[0]
    assert attempts[1][1] == "tenant-b"
    assert len(attempts) == 10
    assert all(attempt == (batch_a, tenant_a) for attempt in [attempts[0], *attempts[2:]])
    assert "Compaction outbox record quarantined" in caplog.text
    assert "private storage details" not in caplog.text


@pytest.mark.parametrize("mismatched_identity", [False, True])
def test_invalid_payload_is_isolated_before_delivery(queue, mocker, caplog, mismatched_identity):
    sessions, row_model, _ = queue
    with sessions.begin() as db:
        failed = db.get(row_model, ("tenant-a", "turn-0"))
        failed.payload = ({**failed.payload, "tenant_id": "tenant-b"} if mismatched_identity
                          else {"invalid": "private payload"})
    store = mocker.Mock()

    assert compaction_outbox.dispatch_compaction(store, ZONE)
    store.enqueue.assert_not_called()
    assert compaction_outbox.dispatch_compaction(store, ZONE)
    assert store.enqueue.call_args.args[1] == "tenant-b"
    assert not compaction_outbox.dispatch_compaction(store, ZONE)

    with sessions() as db:
        failed = db.get(row_model, ("tenant-a", "turn-0"))
        assert failed.attempt_count == 1
        assert failed.quarantined_at is not None
    expected = "_InvalidCompactionIdentity" if mismatched_identity else "ValidationError"
    assert expected in caplog.text
    assert "private payload" not in caplog.text
