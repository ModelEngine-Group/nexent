# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Runtime joins its prepared worker before recording the durable terminal."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException
from redis.exceptions import RedisError

from agentos.identity import ServicePrincipal
from infrastructure.rdb import agent_execution
from infrastructure.rdb.agent_execution import RunIdentity
from nexent.core.concurrency import ThreadCapacityExceeded, ThreadQueueTimedOut
from runtime.agentos.prepared import run as prepared_run

ACTOR = ServicePrincipal("user", "tenant")
IDENTITY = RunIdentity("tenant", "user", 42, "a" * 32)


@pytest.fixture
def terminal(mocker):
    async def inline_finalization(name, fn, *args, lane, owner):
        assert (name, lane, owner) == ("agentos-prepared-finish", "run-finalization", "runtime")
        return fn(*args)

    mocker.patch.object(prepared_run, "run_blocking", side_effect=inline_finalization)

    async def monitor(_identity):
        await asyncio.Event().wait()

    mocker.patch.object(prepared_run, "_wait_for_stop", side_effect=monitor)
    return SimpleNamespace(
        finish=mocker.patch.object(prepared_run, "finish_execution", return_value=True),
        journal=SimpleNamespace(repair_terminal=AsyncMock()),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("worker_fails", [False, True])
@pytest.mark.parametrize("cancellations", [1, 2])
async def test_cancellation_joins_worker_and_records_stopped(mocker, terminal, worker_fails, cancellations):
    entered = asyncio.Event()
    finalizing = asyncio.Event()
    release = asyncio.Event()
    settled = Mock()

    async def run(*_args):
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            finalizing.set()
            await release.wait()
            settled()
            if worker_fails:
                raise RuntimeError("worker cleanup failed")

    mocker.patch.object(prepared_run, "_run_snapshot", side_effect=run)
    producer = asyncio.create_task(prepared_run._produce(object(), ACTOR, IDENTITY, terminal.journal))
    try:
        await asyncio.wait_for(entered.wait(), timeout=2)
        producer.cancel()
        await asyncio.wait_for(finalizing.wait(), timeout=2)
        for _ in range(cancellations - 1):
            producer.cancel()
            await asyncio.sleep(0)
        assert not producer.done()
        terminal.finish.assert_not_called()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(asyncio.shield(producer), timeout=2)
    finally:
        release.set()
        await asyncio.gather(producer, return_exceptions=True)

    settled.assert_called_once_with()
    terminal.finish.assert_called_once_with(IDENTITY, "stopped")
    terminal.journal.repair_terminal.assert_called_once_with("stopped")


@pytest.mark.asyncio
@pytest.mark.parametrize("result", ["completed", "failed"])
async def test_worker_result_drives_execution_and_journal_terminal(mocker, terminal, result):
    async def run(*_args):
        if result == "failed":
            raise RuntimeError("execution failed")
        return result

    mocker.patch.object(prepared_run, "_run_snapshot", side_effect=run)
    await prepared_run._produce(object(), ACTOR, IDENTITY, terminal.journal)
    terminal.finish.assert_called_once_with(IDENTITY, result)
    terminal.journal.repair_terminal.assert_called_once_with(result)


@pytest.mark.asyncio
async def test_journal_write_failure_leaves_execution_terminal_for_reconciliation(mocker, terminal, caplog):
    mocker.patch.object(prepared_run, "_run_snapshot", return_value="completed")
    terminal.journal.repair_terminal.side_effect = RedisError("journal unavailable")

    await prepared_run._produce(object(), ACTOR, IDENTITY, terminal.journal)

    terminal.finish.assert_called_once_with(IDENTITY, "completed")
    terminal.journal.repair_terminal.assert_called_once_with("completed")
    assert "Prepared AgentOS journal will be reconciled" in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [
    ThreadCapacityExceeded("run-finalization", capacity=4, queued=0),
    ThreadQueueTimedOut("run-finalization", timeout_seconds=1),
])
@pytest.mark.parametrize("journal_failed", [False, True])
async def test_rejected_finalization_stops_lease_renewal(mocker, terminal, error, journal_failed):
    live = {"other-run"}
    mocker.patch.object(agent_execution, "_live_run_ids", live)
    prepared_run.run_blocking.side_effect = error
    if journal_failed:
        mocker.patch.object(prepared_run, "_control_io", return_value=None)
        journal = mocker.patch.object(prepared_run, "AsyncRunJournal", autospec=True)
        journal.return_value.start.side_effect = RedisError("offline")
        with pytest.raises(HTTPException) as caught:
            await prepared_run._start_journal(IDENTITY)
        assert caught.value.detail == {"code": "AGENTOS_EVENT_STORE_UNAVAILABLE"}
    else:
        agent_execution.track_execution(IDENTITY)
        mocker.patch.object(prepared_run, "_run_snapshot", return_value="completed")
        await prepared_run._produce(object(), ACTOR, IDENTITY, terminal.journal)

    assert prepared_run.run_blocking.call_args.kwargs["lane"] == "run-finalization"
    terminal.finish.assert_not_called()
    terminal.journal.repair_terminal.assert_not_called()
    assert live == {"other-run"}
