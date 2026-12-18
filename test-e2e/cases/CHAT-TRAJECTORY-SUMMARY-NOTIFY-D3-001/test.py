# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Publish from Runtime into the real Redis-to-PostgreSQL summary path."""

import os
import time
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from uuid import UUID, uuid4

import pytest
from redis import Redis
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from contracts.constants import environment as config
from infrastructure.rdb.account_record import UserAccount, UserTenant
from infrastructure.rdb.client import db_client
from infrastructure.rdb.conversation_record import ConversationRecord
from infrastructure.rdb.trajectory.models import TrajectoryExecution, TrajectoryStatistics
from infrastructure.rdb.trajectory.repository import ExecutionRepository, scope_uuid
from telemetry import bootstrap
from telemetry.trajectory import notifications as trajectory_notifications
from telemetry.trajectory.store import CaptureIdentity
from nexent.core.concurrency import LanePolicy, ManagedThreadSpec, ThreadManager
from ops.services.trajectory.lifecycle import create_maintenance_processor
from ops.services.trajectory.primitives import Budget
from ops.services.trajectory.statistics import SummaryWorker
from runtime.execution.trajectory import configure_runtime_trajectory
from shared.factories.redis_target import deployed_redis_urls
from shared.postgres import postgres_url

pytestmark = [
    pytest.mark.case_id("CHAT-TRAJECTORY-SUMMARY-NOTIFY-D3-001"),
    pytest.mark.stage("D3"),
    pytest.mark.asyncio,
]


@pytest.fixture
def sessions(monkeypatch):
    if config.POSTGRES_HOST:
        engine = db_client.engine
    else:
        engine = create_engine(postgres_url(), hide_parameters=True)
    schema = "trajectory_notify_" + uuid4().hex
    isolated = engine.execution_options(schema_translate_map={"nexent": schema})
    try:
        with isolated.begin() as connection:
            connection.execute(CreateSchema(schema))
            for model in (UserAccount, UserTenant, ConversationRecord, TrajectoryExecution, TrajectoryStatistics):
                model.__table__.create(connection)
        factory = sessionmaker(bind=isolated)
        monkeypatch.setattr(db_client, "session_maker", factory)
        # Compaction uses a fixed schema and is outside the projection contract.
        monkeypatch.setattr(ExecutionRepository, "compact", lambda self: 0)
        yield factory
    finally:
        with engine.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True, if_exists=True))
            assert not inspect(connection).has_schema(schema)
        if engine is not db_client.engine:
            engine.dispose()


@pytest.fixture
def wire(monkeypatch):
    url = config.REDIS_BACKEND_URL or deployed_redis_urls()[1]
    channel = trajectory_notifications.CHANNEL + ":test:" + uuid4().hex
    monkeypatch.setattr(config, "REDIS_BACKEND_URL", url)
    monkeypatch.setattr(trajectory_notifications, "CHANNEL", channel)
    with Redis.from_url(url, socket_timeout=2, socket_connect_timeout=2) as client:
        yield client, channel
        wait_for(
            lambda: subscriber_count(client, channel) == 0, deadline=time.monotonic() + 2,
            description="Ops subscription was not released",
        )


@pytest.fixture
def trajectory(monkeypatch, sessions, wire):
    identity = CaptureIdentity("tenant", "owner", "1", "7")
    with sessions.begin() as session:
        session.add(UserAccount(
            user_id=identity.owner_user_id, user_roles=["USER"],
            created_by=identity.owner_user_id, updated_by=identity.owner_user_id, delete_flag="N",
        ))
        session.add(UserTenant(
            user_id=identity.owner_user_id, tenant_id=identity.tenant_id,
            created_by=identity.owner_user_id, updated_by=identity.owner_user_id, delete_flag="N",
        ))
        session.add(ConversationRecord(
            conversation_id=int(identity.conversation_id), agent_id=int(identity.root_agent_id),
            created_by=identity.owner_user_id, updated_by=identity.owner_user_id, delete_flag="N",
        ))
    with TemporaryDirectory(prefix="trajectory-notify-") as root:
        monkeypatch.setattr(config, "TRAJECTORY_ROOT_DIR", root)
        monkeypatch.setattr(config, "TRAJECTORY_STORAGE_MODE", "single_node")
        monkeypatch.setattr(config, "TRAJECTORY_READ_ENABLED", True)
        monkeypatch.setattr(config, "TRAJECTORY_SUMMARY_MAX_BYTES", 3 * 1024**2)
        monkeypatch.setattr(bootstrap, "configure_trajectory", lambda processor, observer: None)
        runtime = configure_runtime_trajectory()
        ops_store = create_maintenance_processor(config).store
        assert runtime.store is not ops_store
        yield identity, runtime.store, ops_store
    assert not Path(root).exists()


def subscriber_count(client, channel):
    return client.pubsub_numsub(channel)[0][1]


def wait_for(check, *, deadline, description):
    while time.monotonic() < deadline:
        result = check()
        if result:
            return result
        time.sleep(0.02)
    pytest.fail(description)


@asynccontextmanager
async def running_summary(store):
    worker = SummaryWorker(
        store, ExecutionRepository(),
        subscriber=trajectory_notifications.PublicationSubscriber(config.REDIS_BACKEND_URL),
    )
    manager = ThreadManager("trajectory-summary-notify", {"background-service": LanePolicy("background-service", 1, 0)})
    manager.start()
    try:
        execution = manager.register_service(
            ManagedThreadSpec("trajectory-summary-compensation", __name__, close_hook=worker.request_stop),
            worker.run,
        )
        manager.start_service(execution.execution_id)
        yield worker
    finally:
        await manager.shutdown(timeout=5)
        assert manager.snapshot().active_count == 0


def append_execution(store, identity, *, payload_bytes):
    run_id = str(uuid4())
    turn = ExecutionRepository().begin(identity, run_id)
    ownership = {
        "tenant.id": identity.tenant_id, "nexent.owner_user_id": identity.owner_user_id,
        "conversation.id": identity.conversation_id, "session.id": identity.conversation_id,
        "nexent.trace_id": identity.conversation_id, "nexent.trajectory_id": run_id,
    }

    def span(index, kind, **fields):
        span_id = f"{index:016x}"
        attributes = {"nexent.record_id": span_id, "openinference.span.kind": kind, **ownership, **fields}
        return {
            "traceId": UUID(run_id).hex, "spanId": span_id, "name": kind,
            "startTimeUnixNano": "1000000000", "endTimeUnixNano": "1020000000",
            "attributes": [
                {"key": key, "value": {"stringValue": value}} for key, value in attributes.items()
            ],
        }

    root = span(1, "AGENT", **{"fixture.payload": "a" * payload_bytes})
    root["attributes"].append({"key": "nexent.trajectory.root", "value": {"boolValue": True}})
    model = span(2, "LLM", **{
        "nexent.parent_record_id": root["spanId"], "llm.model_name": "fixture-model",
        "llm.token_count.prompt": "4", "llm.token_count.completion": "2",
        "llm.token_count.total": "6",
    })
    requests = [{"resourceSpans": [{"scopeSpans": [{"spans": [root, model]}]}]}]
    with store.start(identity, run_id, str(uuid4()), core_type="jiuwen", turn_no=turn) as writer:
        receipt = writer.append(requests, batch_id=str(uuid4()), expected_offset=0)
        before_publish = time.monotonic()
        writer.finish("completed")
    return run_id, receipt["confirmed_bytes"], before_publish


def summary(sessions, run_id):
    with sessions() as session:
        row = session.get(TrajectoryExecution, run_id)
        return row.status, row.total_tokens, tuple(row.models), row.update_time


def assert_summary(sessions, run_id):
    values = summary(sessions, run_id)
    assert values[:3] == ("success", 6, ("fixture-model",))
    return values


async def test_notification_updates_target_before_next_scan(trajectory, sessions, wire, record_property):
    identity, runtime_store, ops_store = trajectory
    client, channel = wire
    async with running_summary(ops_store) as worker:
        wait_for(
            lambda: worker._next_scan > time.monotonic() and subscriber_count(client, channel) == 1,
            deadline=time.monotonic() + 5, description="Initial scan and subscription did not complete",
        )
        # Write an older run that cannot be projected with the active budget.
        old, old_bytes, _ = append_execution(runtime_store, identity, payload_bytes=1400 * 1024)
        assert old_bytes * 3 > config.TRAJECTORY_SUMMARY_MAX_BYTES
        new, size, start = append_execution(runtime_store, identity, payload_bytes=700 * 1024)
        assert 700 * 1024 <= size < 720 * 1024
        assert summary(sessions, old)[0] == "unarchived"
        wait_for(
            lambda: summary(sessions, new)[0] == "success", deadline=start + 5,
            description="Notified summary did not reach PostgreSQL within five seconds",
        )
        elapsed = time.monotonic() - start
        record_property("archive_bytes", size)
        record_property("publish_to_summary_seconds", round(elapsed, 3))
        persisted = assert_summary(sessions, new)
        assert worker._next_scan > time.monotonic()
        assert summary(sessions, old)[0] == "unarchived"
        revisions = scope_uuid("tenant", identity.tenant_id)
        with sessions() as session:
            revision = session.get(TrajectoryStatistics, revisions).source_revision

        projected = Event()
        sync = worker.projector.sync

        def observe(owner, check, *, trajectory_id=None):
            result = sync(owner, check, trajectory_id=trajectory_id)
            if trajectory_id == new:
                projected.set()
            return result

        worker.projector.sync = observe
        trajectory_notifications.publish(config.REDIS_BACKEND_URL, identity, new)
        assert projected.wait(timeout=5), "Ops did not process the duplicate notification"
        assert summary(sessions, new) == persisted
        with sessions() as session:
            assert session.get(TrajectoryStatistics, revisions).source_revision == revision


async def test_periodic_reconciliation_recovers_missed_notification(trajectory, sessions, wire):
    identity, runtime_store, ops_store = trajectory
    client, channel = wire
    async with running_summary(ops_store):
        wait_for(
            lambda: subscriber_count(client, channel) == 1, deadline=time.monotonic() + 5,
            description="Ops did not subscribe to publication notifications",
        )
    wait_for(
        lambda: subscriber_count(client, channel) == 0, deadline=time.monotonic() + 2,
        description="Stopped Ops worker still has a subscriber",
    )

    run, size, _ = append_execution(runtime_store, identity, payload_bytes=4096)
    assert summary(sessions, run)[0] == "unarchived"
    archive = SummaryWorker(ops_store, ExecutionRepository()).projector.archive
    row = {
        "tenant_id": identity.tenant_id, "user_id": identity.owner_user_id,
        "conversation_id": identity.conversation_id, "agent_id": identity.root_agent_id,
    }
    with archive.opened(row, run, Budget(seconds=5, max_bytes=3 * 1024**2)) as (fd, _, confirmed):
        assert confirmed["capture_state"] == "ready"
        assert os.fstat(fd).st_size == confirmed["confirmed_bytes"] == size

    async with running_summary(ops_store):
        wait_for(
            lambda: summary(sessions, run)[0] == "success", deadline=time.monotonic() + 5,
            description="Startup reconciliation did not fill the missed summary",
        )
        assert_summary(sessions, run)
