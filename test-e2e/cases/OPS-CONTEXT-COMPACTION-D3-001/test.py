# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Bridge committed chat turn metrics through isolated PostgreSQL and Elasticsearch."""

import json
import os
from datetime import date, datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from elasticsearch import Elasticsearch
from sqlalchemy import URL, create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema

from contracts.conversation.messages import MessageSource
from infrastructure.rdb import compaction_outbox, conversation_turn_metrics
from infrastructure.rdb.conversation_record import ConversationMessage, ConversationMessageUnit
from ops.services.monitoring.compaction import COMPACTION_MONITORING, read_compaction
from ops.db.monitoring.index import DAILY, FACTS, install_templates
from ops.services.monitoring.aggregation import Monitoring
from ops.db.monitoring.control import ControlStore


pytestmark = [pytest.mark.case_id("OPS-CONTEXT-COMPACTION-D3-001"), pytest.mark.stage("D3")]


@pytest.fixture
def storage(monkeypatch):
    prefix = "OPS_MONITORING_TEST_"
    if os.environ.get(prefix + "ISOLATED") != "1":
        pytest.skip("BLOCKED_BY_DEPENDENCY: isolated Ops PostgreSQL and Elasticsearch are required")
    url = URL.create(
        "postgresql+psycopg2", username=os.environ[prefix + "POSTGRES_USER"],
        password=os.environ[prefix + "POSTGRES_PASSWORD"], host=os.environ[prefix + "POSTGRES_HOST"],
        port=int(os.environ[prefix + "POSTGRES_PORT"]), database=os.environ[prefix + "POSTGRES_DB"],
    )
    # The shared runtime owns both databases and destroys their volumes during cleanup.
    business = create_engine(url.set(database="nexent"))
    ops = create_engine(url)
    sessions = sessionmaker(business)
    monkeypatch.setattr(compaction_outbox, "get_db_session", sessions.begin)
    monkeypatch.setattr(conversation_turn_metrics, "get_db_session", sessions.begin)
    monkeypatch.setattr(conversation_turn_metrics, "OPS_MONITORING_ENABLED", True)
    tables = [ConversationMessage.__table__, ConversationMessageUnit.__table__, compaction_outbox.CompactionOutbox.__table__]
    try:
        with business.begin() as conn:
            conn.execute(CreateSchema("nexent", if_not_exists=True))
            for table in tables:
                table.create(conn)
        with Elasticsearch(os.environ[prefix + "ES_HOST"], request_timeout=10) as es:
            assert not es.indices.get(index="monitoring-*", allow_no_indices=True)
            install_templates(es, 0, [COMPACTION_MONITORING])
            zone = ZoneInfo("Asia/Shanghai")
            service = Monitoring(ControlStore(ops), es, zone, {"compaction": COMPACTION_MONITORING})
            try:
                yield sessions, service
            finally:
                for index in es.indices.get(index="monitoring-*", allow_no_indices=True):
                    es.indices.delete(index=index)
                for template in (FACTS, DAILY):
                    es.options(ignore_status=404).indices.delete_index_template(name=template)
    finally:
        business.dispose()
        ops.dispose()


def _confirmed_turn(sessions, message_id, tenant, agent, count, started, estimate):
    run = f"compaction-{message_id}"
    data = {
        "schema_version": 1, "run_id": run, "usage": {"coverage": {}}, "context": {},
        "compaction": {"applied_count": count, "latest": estimate},
        "ops_compaction_scope": {"agent_id": agent, "execution_started_at": started},
    }
    with sessions.begin() as session:
        session.add(ConversationMessage(
            message_id=message_id, conversation_id=1, created_by="owner", delete_flag="N",
            message_role="assistant", status="completed",
        ))
        session.add(ConversationMessageUnit(
            unit_id=message_id, message_id=message_id, unit_type="turn_metrics_pending",
            unit_content=json.dumps(data), unit_status="completed", delete_flag="N",
        ))
    turn = SimpleNamespace(
        assistant_message_id=message_id, reference=SimpleNamespace(run_id=run, conversation_id=1),
        user_id="owner", tenant_id=tenant, message_source=MessageSource.CHAT,
    )
    canonical = conversation_turn_metrics.finalize_turn_metrics(turn)
    assert canonical["compaction"]["applied_count"] == count
    assert conversation_turn_metrics.finalize_turn_metrics(turn) == canonical


def test_confirmed_turns_retry_and_publish_with_root_attribution(storage, monkeypatch):
    sessions, service = storage
    for message, tenant, agent, count, started, estimate in [
        (1, "tenant-a", 21, 1, "2026-12-13T17:00:00Z", {"before_tokens": 100, "after_tokens": 50}),
        (2, "tenant-a", 21, 2, "2026-12-13T17:00:00Z", {"before_tokens": 900, "after_tokens": 810}),
        (3, "tenant-a", 22, 0, "2026-12-14T17:00:00Z", None),
        (4, "tenant-a", 21, 1, "2026-12-14T17:00:00Z", None),
        (5, "tenant-b", 21, 90, "2026-12-14T17:00:00Z", {"before_tokens": 500, "after_tokens": 5}),
    ]:
        _confirmed_turn(sessions, message, tenant, agent, count, started, estimate)

    outbox = compaction_outbox.CompactionOutbox
    with sessions() as session:
        now = session.scalar(select(func.max(outbox.next_attempt_at)))
    assert now is not None

    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now if tz is None else now.astimezone(tz)

    monkeypatch.setattr(compaction_outbox, "datetime", FixedClock)
    first_handoff = []

    def interrupted_handoff(*args):
        first_handoff.append(args)
        service.store.enqueue(*args)
        raise ConnectionError("Simulated interruption after Ops commits the batch")

    assert compaction_outbox.dispatch_compaction(SimpleNamespace(enqueue=interrupted_handoff), service.zone)
    queued_key = ("tenant-a", "compaction-1")
    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(outbox)) == 5
        deferred = session.scalars(select(outbox).filter_by(tenant_id=queued_key[0], run_id=queued_key[1])).one()
        assert deferred.attempt_count == 1
        retry_at = deferred.next_attempt_at
        assert retry_at > now
    for _ in range(4):
        assert compaction_outbox.dispatch_compaction(service.store, service.zone)
    assert not compaction_outbox.dispatch_compaction(service.store, service.zone)
    with sessions() as session:
        assert [(row.tenant_id, row.run_id) for row in session.scalars(select(outbox))] == [queued_key]

    now = retry_at
    replayed = []

    def retry_handoff(*args):
        replayed.append(args)
        service.store.enqueue(*args)

    assert compaction_outbox.dispatch_compaction(SimpleNamespace(enqueue=retry_handoff), service.zone)
    assert replayed == first_handoff
    assert not compaction_outbox.dispatch_compaction(service.store, service.zone)

    for _ in range(4):
        assert service.apply_batch("tenant-a", "compaction")
    assert not service.apply_batch("tenant-a", "compaction")
    assert service.apply_batch("tenant-b", "compaction")
    service.publish("tenant-a", "compaction")
    service.publish("tenant-b", "compaction")

    start, end = date(2026, 12, 14), date(2026, 12, 15)
    all_a = read_compaction(service, tenant="tenant-a", start=start, end=end)["data"]
    assert all_a == {"known_turn_count": 4, "compressed_turn_count": 3, "applied_count": 4,
                     "compressed_turn_rate": 0.75, "sample_dates": ["2026-12-14", "2026-12-15"],
                     "savings_sample_count": 2, "token_savings_amount": "140", "token_savings_rate": 0.14}
    with_estimates = read_compaction(service, tenant="tenant-a", start=start, end=start, agent_id=21)["data"]
    assert (with_estimates["applied_count"], with_estimates["token_savings_rate"]) == (3, 0.14)
    without_estimates = read_compaction(service, tenant="tenant-a", start=end, end=end, agent_id=21)["data"]
    assert (without_estimates["applied_count"], without_estimates["savings_sample_count"],
            without_estimates["token_savings_rate"]) == (1, 0, None)
    zero = read_compaction(service, tenant="tenant-a", start=end, end=end, agent_id=22)["data"]
    assert (zero["known_turn_count"], zero["compressed_turn_rate"], zero["applied_count"]) == (1, 0, 0)
    assert zero["token_savings_amount"] is None
    assert zero["token_savings_rate"] is None
    peer = read_compaction(service, tenant="tenant-b", start=start, end=end)["data"]
    assert (peer["applied_count"], peer["savings_sample_count"], peer["token_savings_rate"]) == (90, 1, 0.99)
