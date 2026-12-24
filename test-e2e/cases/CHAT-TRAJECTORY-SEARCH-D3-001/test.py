# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Exercise the real archive, notification, worker and database boundaries."""

import time
from contextlib import asynccontextmanager
from functools import partial
from threading import Event
from uuid import uuid4

import pytest
from contracts.constants import environment as config
from nexent.core.concurrency import LanePolicy, ManagedThreadSpec, ThreadManager
from ops.services.trajectory.statistics import SummaryWorker
from ops.services.trajectory.step_index import StepIndexWorker
from redis import Redis
from shared import trajectory_search
from shared.factories.redis_target import deployed_redis_urls
from shared.trajectory_search import OWNER, SENTINEL, steps, summary, write_run
from sqlalchemy import event

from infrastructure.rdb.trajectory.models import TrajectoryExecution
from infrastructure.rdb.trajectory.repository import STEP_INDEX_VERSION
from infrastructure.redis import trajectory_notifications as notifications

sandbox = trajectory_search.sandbox

pytestmark = [pytest.mark.case_id("CHAT-TRAJECTORY-SEARCH-D3-001"), pytest.mark.stage("D3"), pytest.mark.asyncio]


def wait_for(check, description):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(0.02)
    pytest.fail(description)


@pytest.fixture
def wire(sandbox, monkeypatch):
    url = config.REDIS_BACKEND_URL or deployed_redis_urls()[1]
    channel = notifications.CHANNEL + ":test:" + uuid4().hex
    monkeypatch.setattr(notifications, "CHANNEL", channel)
    sandbox.writer.on_publish = partial(notifications.publish, url)
    with Redis.from_url(url, socket_timeout=2, socket_connect_timeout=2) as client:

        def count():
            return client.pubsub_numsub(channel)[0][1]

        try:
            yield url, count
        finally:
            wait_for(lambda: count() == 0, "Redis subscriber still active")


@asynccontextmanager
async def running(env, wire):
    url, count = wire
    writer = StepIndexWorker(env.reader, env.repo)
    worker = SummaryWorker(
        env.reader, env.repo, subscriber=notifications.PublicationSubscriber(url), step_worker=writer
    )
    manager = ThreadManager("trajectory-search", {"background-service": LanePolicy("background-service", 2, 0)})
    manager.start()
    try:
        for name, service in (("trajectory-steps", writer), ("trajectory-summary", worker)):
            registration = manager.register_service(
                ManagedThreadSpec(name, __name__, close_hook=service.request_stop),
                service.run,
            )
            manager.start_service(registration.execution_id)
        wait_for(lambda: worker._next_scan > time.monotonic() and count() == 1, "Startup scan or Redis failed")
        yield worker
    finally:
        await manager.shutdown(timeout=5)
        assert manager.snapshot().active_count == 0


def ready(env, key):
    row = summary(env, key)
    return row.step_index_state == "ready" and row.index_version == STEP_INDEX_VERSION


async def test_published_nodes_are_idempotent(sandbox, wire, record_property):
    async with running(sandbox, wire) as worker:
        start = time.monotonic()
        key = write_run(sandbox, detailed=True)
        wait_for(lambda: summary(sandbox, key).status == "success", "Summary missing")
        elapsed = time.monotonic() - start
        record_property("publish_to_summary_seconds", round(elapsed, 3))
        assert elapsed < 5
        wait_for(lambda: ready(sandbox, key), "Steps missing")
        rows = steps(sandbox, key)
        assert [row.node_id for row in rows] == [f"node-{i}" for i in range(1, 8)]
        assert not rows[2].dispatched and rows[2].step_status == "rejected"
        assert rows[3].step_status == "failed" and rows[3].recovered_by == rows[4].node_id
        assert sum(r.dispatched for r in rows) == 4
        assert rows[5].same_target and rows[5].parameters_changed is False and rows[5].result_changed is False
        assert rows[6].parameters_changed is None
        assert all(SENTINEL not in str(vars(row)) for row in rows)
        done = Event()
        sync = worker.projector.sync

        def observe(*args, **options):
            sync(*args, **options)
            if options.get("trajectory_id") == key:
                done.set()

        worker.projector.sync = observe
        notifications.publish(wire[0], OWNER, key)
        assert done.wait(5)
        assert [r.step_id for r in steps(sandbox, key)] == [r.step_id for r in rows]


async def test_rebuild_after_lost_notification_and_version_change(sandbox, wire, record_property):
    assert wire[1]() == 0
    key = write_run(sandbox)
    assert summary(sandbox, key).status == "unarchived"
    start = time.monotonic()
    async with running(sandbox, wire):
        wait_for(lambda: ready(sandbox, key), "Missed publication not recovered")
        record_property("startup_recovery_seconds", round(time.monotonic() - start, 3))
        before = steps(sandbox, key)
        previous = summary(sandbox, key)
    with sandbox.sessions.begin() as session:
        session.get(TrajectoryExecution, key).index_version = STEP_INDEX_VERSION - 1
    async with running(sandbox, wire):
        wait_for(lambda: ready(sandbox, key), "Outdated projection was not rebuilt")
        after = steps(sandbox, key)
        assert len(before) == len(after) == 2
        assert [r.node_id for r in after] == [r.node_id for r in before]
        assert not {r.step_id for r in after}.intersection(r.step_id for r in before)
        assert summary(sandbox, key).confirmed_sha256 == previous.confirmed_sha256


async def test_step_transaction_rollback_and_independent_retry(sandbox, wire):
    interrupted = Event()
    engine = sandbox.sessions.kw["bind"]

    def interrupt_after_insert(conn, cursor, statement, parameters, context, many):
        if statement.startswith("INSERT INTO") and "trajectory_step_t" in statement:
            interrupted.set()
            raise RuntimeError("Simulated projection outage")

    async with running(sandbox, wire) as worker:
        event.listen(engine, "after_cursor_execute", interrupt_after_insert)
        try:
            key = write_run(sandbox)
            assert interrupted.wait(5)
            wait_for(lambda: key not in worker.projector.step_worker._keys, "Writer did not finish rollback")
            row = summary(sandbox, key)
            assert row.status == "success" and row.step_index_state in ("failed", "pending")
            assert not steps(sandbox, key)
        finally:
            event.remove(engine, "after_cursor_execute", interrupt_after_insert)
        notifications.publish(wire[0], OWNER, key)
        wait_for(lambda: ready(sandbox, key), "Retry failed with a warm summary cache")
        assert len(steps(sandbox, key)) == 2
