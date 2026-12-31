# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Runtime owns discovery and shutdown without replaying failed uploads."""

import asyncio
import logging
from contextlib import contextmanager
from threading import Event
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from agentos.errors import RuntimeUpstreamError
from nexent.storage.errors import InvalidInput, OperationCancelled, OutcomeUnknown, ScopeDenied, Unavailable
from runtime.knowledge_base.ingestion import dispatch


@pytest.fixture
def cycle(mocker):
    events = []
    rows = [
        {"job_id": char * 32, "tenant_id": "tenant-" + char, "user_id": "user-" + char,
         "knowledge_id": knowledge_id, "file_id": char * 32, "file_version": 0, "operation": "upload"}
        for knowledge_id, char in enumerate(("a", "b"), start=1)
    ]
    records = Mock()
    records.query.return_value.items = rows
    records.query.return_value.next_cursor = None

    @contextmanager
    def ports(*, context):
        try:
            yield records
        finally:
            events.append("discovery-closed")

    async def blocking(_name, action, *args, **kwargs):
        assert kwargs.pop("lane") == "data-process"
        assert kwargs.pop("owner") == "runtime.knowledge_base"
        return action(*args, **kwargs)

    mocker.patch.object(dispatch, "knowledge_dispatch_ports", ports)
    mocker.patch.object(dispatch, "run_blocking", blocking)
    worker = SimpleNamespace(process=AsyncMock(), operation_seconds=30)

    async def execute(*args, **kwargs):
        assert events == ["discovery-closed"]

    worker.process.side_effect = execute
    workers = {"upload": worker, "delete": SimpleNamespace(process=AsyncMock(), operation_seconds=30)}
    return SimpleNamespace(**locals())


async def test_discovery_closes_before_execution_and_preserves_both_actors(cycle):
    s = cycle
    assert await dispatch.dispatch_once(s.workers, owner_id="owner", stop=Event()) == 2
    assert s.records.query.call_args.args[2].limit == 100
    calls = s.worker.process.call_args_list
    assert [c.args[1].tenant_id for c in calls] == ["tenant-a", "tenant-b"]
    assert [c.args[1].user_id for c in calls] == ["user-a", "user-b"]
    assert [c.args[0].job_id for c in calls] == ["a" * 32, "b" * 32]
    assert all(c.kwargs["owner_id"] == "owner" for c in calls)


async def test_stop_between_jobs_does_not_start_next_upload(cycle):
    stop = Event()
    cycle.worker.process.side_effect = lambda *a, **kw: stop.set()
    assert await dispatch.dispatch_once(cycle.workers, owner_id="owner", stop=stop) == 1
    cycle.worker.process.assert_awaited_once()


async def test_transient_scan_error_keeps_cursor_and_recovers(cycle, monkeypatch):
    stop = Event()
    delays = []
    async def sleep(seconds):
        delays.append(seconds)
        if len(delays) == 4:
            stop.set()

    cycle.records.query.side_effect = [
        SimpleNamespace(items=(), next_cursor="second"), Unavailable(), Unavailable(),
        SimpleNamespace(items=(), next_cursor=None),
    ]
    monkeypatch.setattr(dispatch.asyncio, "sleep", sleep)
    await dispatch.serve(cycle.workers, owner_id="owner", stop=stop)
    assert [call.args[2].cursor for call in cycle.records.query.call_args_list] == [
        None, "second", "second", "second",
    ]
    assert delays == [1, 1, 2, 1]
    cycle.worker.process.assert_not_awaited()


async def test_unexpected_scan_error_still_fails(cycle):
    cycle.records.query.side_effect = InvalidInput()
    with pytest.raises(InvalidInput):
        await dispatch.serve(cycle.workers, owner_id="owner", stop=Event())
    cycle.records.query.assert_called_once()
    cycle.worker.process.assert_not_awaited()


async def test_upload_error_exits_without_retry_or_next_job(cycle):
    cycle.rows[1]["knowledge_id"] = cycle.rows[0]["knowledge_id"]
    cycle.worker.process.side_effect = Unavailable()
    with pytest.raises(Unavailable):
        await dispatch.serve(cycle.workers, owner_id="owner", stop=Event())
    cycle.records.query.assert_called_once()
    cycle.worker.process.assert_awaited_once()


@pytest.mark.parametrize("error", [RuntimeUpstreamError(403, b"", {}), ScopeDenied(), OperationCancelled()])
async def test_deleted_or_revoked_upload_does_not_stop_next_job(cycle, caplog, error):
    cycle.rows[1]["knowledge_id"] = cycle.rows[0]["knowledge_id"]
    cycle.worker.process.side_effect = [error, None]

    assert await dispatch.dispatch_once(cycle.workers, owner_id="owner", stop=Event()) == 1
    assert [call.args[0].job_id for call in cycle.worker.process.await_args_list] == ["a" * 32, "b" * 32]
    assert "knowledge_upload_dispatch_job_failed" in caplog.text


@pytest.mark.parametrize("owner,seconds", [("", 1), ("a" * 101, 1), ("owner", True),
                                           ("owner", 0), ("owner", float("nan"))])
async def test_invalid_root_parameters_never_open_storage(cycle, owner, seconds):
    with pytest.raises(InvalidInput):
        await dispatch.serve(cycle.workers, owner_id=owner, stop=Event(), poll_seconds=seconds)
    cycle.records.query.assert_not_called()


async def test_stopped_root_never_opens_storage(cycle):
    stop = Event()
    stop.set()
    assert await dispatch.dispatch_once(cycle.workers, owner_id="owner", stop=stop) == 0
    cycle.records.query.assert_not_called()


async def test_lifespan_owns_task_and_cancels_active_worker(cycle):
    cycle.rows[1]["knowledge_id"] = cycle.rows[0]["knowledge_id"]
    app = SimpleNamespace(state=SimpleNamespace())
    started, finished = asyncio.Event(), asyncio.Event()
    cancellation = []

    async def execute(*args, **kwargs):
        cancellation.append(kwargs["context"].cancelled)
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            assert cancellation[0].is_set()
            finished.set()

    cycle.worker.process.side_effect = execute
    async with dispatch.knowledge_lifespan(app, workers=cycle.workers):
        await asyncio.wait_for(started.wait(), 2)
        owned = app.state.required_background_tasks
        assert len(owned) == 1 and not owned[0].done()
    assert finished.is_set() and owned[0].done()
    assert app.state.required_background_tasks == ()
    cycle.worker.process.assert_awaited_once()


async def test_failed_lifespan_task_stays_failed_without_restart(cycle, caplog):
    cycle.rows[1]["knowledge_id"] = cycle.rows[0]["knowledge_id"]
    app = SimpleNamespace(state=SimpleNamespace())
    cycle.worker.process.side_effect = RuntimeError("private-secret")
    with caplog.at_level(logging.WARNING):
        async with dispatch.knowledge_lifespan(app, workers=cycle.workers):
            task, = app.state.required_background_tasks
            await asyncio.wait({task}, timeout=2)
            assert task.done() and isinstance(task.exception(), RuntimeError)
            await asyncio.sleep(0)
            cycle.worker.process.assert_awaited_once()
    assert "knowledge_dispatch_failed" in caplog.text
    assert "private-secret" not in caplog.text


def test_default_worker_reuses_existing_limits_and_model_authority(mocker):
    from contracts.constants import environment
    from runtime.knowledge_base import composition as knowledge

    service = SimpleNamespace(client=Mock(), models=Mock())
    mocker.patch.object(knowledge, "default_service", return_value=service)
    mocker.patch.object(environment, "MAX_KNOWLEDGE_FILE_SIZE_BYTES", 12345)
    mocker.patch.object(environment, "MAX_TIMEOUT", 3600)
    workers = dispatch.default_workers()
    worker = workers["upload"]
    assert worker.client is service.client and worker.models is service.models
    assert worker.operation_seconds == 3600
    assert worker.max_artifact_bytes == worker.max_source_bytes == 12345
    assert workers["delete"].client is service.client
    assert workers["delete"].operation_seconds == 3600


async def test_dispatch_selects_delete_worker_from_trusted_metadata(cycle):
    cycle.rows[1]["operation"] = "delete"
    assert await dispatch.dispatch_once(cycle.workers, owner_id="owner", stop=Event()) == 2
    cycle.worker.process.assert_awaited_once()
    deletion = cycle.workers["delete"].process
    deletion.assert_awaited_once()
    assert deletion.call_args.args[0].job_id == "b" * 32
    assert deletion.call_args.args[1].user_id == "user-b"


async def test_unknown_document_deletion_allows_next_upload(cycle, caplog):
    cycle.rows[0]["operation"] = "delete"
    deletion = cycle.workers["delete"].process
    deletion.side_effect = OutcomeUnknown()
    assert await dispatch.dispatch_once(cycle.workers, owner_id="owner", stop=Event()) == 1
    deletion.assert_awaited_once()
    cycle.worker.process.assert_awaited_once()
    assert "knowledge_delete_dispatch_job_failed" in caplog.text


async def test_slow_delete_preserves_base_order_and_leaves_three_dispatch_slots(cycle):
    rows = [
        {**cycle.rows[0], "job_id": str(i) * 32, "knowledge_id": knowledge_id}
        for i, knowledge_id in enumerate((1, 1, 2, 3, 4, 5))
    ]
    rows[0]["operation"] = "delete"
    cycle.records.query.return_value.items = rows
    release_delete, release_upload, four_started, fifth_base_started = (asyncio.Event() for _ in range(4))
    started = []

    async def process(lookup, *args, **kwargs):
        started.append(lookup.job_id)
        if len(started) == 4:
            four_started.set()
        if lookup.job_id == rows[5]["job_id"]:
            fifth_base_started.set()
        if lookup.job_id == rows[0]["job_id"]:
            await release_delete.wait()
            raise OutcomeUnknown()
        await release_upload.wait()

    cycle.worker.process.side_effect = process
    cycle.workers["delete"].process.side_effect = process
    batch = asyncio.create_task(dispatch.dispatch_once(cycle.workers, owner_id="owner", stop=Event()))
    try:
        await asyncio.wait_for(four_started.wait(), 2)
        assert started == [rows[index]["job_id"] for index in (0, 2, 3, 4)]
        release_upload.set()
        await asyncio.wait_for(fifth_base_started.wait(), 2)
        assert rows[1]["job_id"] not in started
        release_delete.set()
        assert await asyncio.wait_for(batch, 2) == 5
        assert set(started) == {row["job_id"] for row in rows}
    finally:
        batch.cancel()
        await asyncio.gather(batch, return_exceptions=True)


def test_data_process_lanes_are_bounded_and_separate_from_control_io():
    from management.thread_management import config_thread_manager
    from runtime.execution.threads import runtime_thread_manager

    for manager in (config_thread_manager, runtime_thread_manager):
        lanes = {lane.name: lane for lane in manager.snapshot().lanes}
        assert lanes["data-process"].max_workers == 4
        assert lanes["data-process"].max_queue_size == 16
        assert lanes["control-io"].max_workers == 16

async def test_serve_reaches_following_page_when_first_page_is_denied(cycle):
    stop = Event()
    cycle.records.query.side_effect = [
        SimpleNamespace(items=[cycle.rows[0]] * 100, next_cursor="later"),
        SimpleNamespace(items=[cycle.rows[1]], next_cursor=None),
    ]

    async def process(lookup, actor, **kwargs):
        if actor.tenant_id == "tenant-a":
            raise RuntimeUpstreamError(403, b"", {})
        stop.set()

    cycle.worker.process.side_effect = process
    await dispatch.serve(cycle.workers, owner_id="owner", stop=stop, poll_seconds=0.01)
    assert [call.args[2].cursor for call in cycle.records.query.call_args_list] == [None, "later"]
    assert cycle.worker.process.await_count == 101
    assert cycle.worker.process.await_args.args[1].tenant_id == "tenant-b"
