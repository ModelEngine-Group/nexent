# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exercise shared stop reconciliation and its lease fence."""

import asyncio
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.exc import OperationalError

from infrastructure.rdb.agent_execution import RunIdentity
from nexent.core.concurrency import ThreadCapacityExceeded
from runtime.agentos.stop_monitor import PreparedRunStops


def identity(index):
    return RunIdentity("tenant", "user", index + 1, f"{index:032x}")


@pytest.mark.asyncio
async def test_one_batch_for_concurrent_runs_and_wake_only_the_matching_generation():
    first, second = identity(0), identity(1)
    runs = [first, second, *(identity(i) for i in range(2, 60))]
    checking = asyncio.Event()
    unblock = asyncio.Event()

    async def check(batch):
        checking.set()
        await unblock.wait()
        return {run: 60 for run in batch if run != second}

    read = AsyncMock(side_effect=check)
    monitor = PreparedRunStops(read, interval=10)
    waits = [asyncio.create_task(monitor.wait(run)) for run in runs]
    try:
        await asyncio.wait_for(checking.wait(), 1)
        read.assert_awaited_once_with(tuple(runs))
        with pytest.raises(RuntimeError, match="already watching"):
            await asyncio.wait_for(monitor.wait(first), 1)
        monitor.notify(RunIdentity("other-tenant", first.user_id, first.conversation_id, first.run_id))
        await asyncio.sleep(0)
        assert not any(task.done() for task in waits)
        monitor.notify(first)
        await asyncio.wait_for(waits[0], 1)
        assert not waits[1].done()
        unblock.set()
        await asyncio.wait_for(waits[1], 1)
        assert not any(task.done() for task in waits[2:])
        assert read.await_count == 1
    finally:
        unblock.set()
        for task in waits:
            task.cancel()
        await asyncio.gather(*waits, return_exceptions=True)
        await monitor.close()


@pytest.mark.asyncio
async def test_transient_db_or_lane_failure_retries_without_aborting_run():
    run = identity(1)
    recovered = asyncio.Event()

    async def check(batch):
        if read.await_count == 1:
            raise ThreadCapacityExceeded("control-io", 1, 0)
        if read.await_count == 2:
            raise OperationalError("check", {}, RuntimeError())
        recovered.set()
        return {run: 60}

    read = AsyncMock(side_effect=check)
    monitor = PreparedRunStops(read, interval=0.001)
    lost = asyncio.Event()
    waiter = asyncio.create_task(monitor.wait(run, lost))
    try:
        await asyncio.wait_for(recovered.wait(), 1)
        assert not waiter.done()
        lost.set()
        await asyncio.wait_for(waiter, 1)
    finally:
        waiter.cancel()
        await asyncio.gather(waiter, return_exceptions=True)
        await monitor.close()


@pytest.mark.asyncio
async def test_unresponsive_database_cannot_extend_last_verified_lease():
    run = identity(2)
    stuck = asyncio.Event()

    async def check(_):
        if read.await_count == 1:
            return {run: 0.05}
        await stuck.wait()
        return {run: 60}

    read = AsyncMock(side_effect=check)
    monitor = PreparedRunStops(read, interval=0.001)
    try:
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(2) as outer:
                await monitor.wait(run)
        assert not outer.expired()
        assert read.await_count == 2
    finally:
        stuck.set()
        await monitor.close()


@pytest.mark.asyncio
async def test_last_run_leaving_does_not_start_a_second_query_when_a_new_run_arrives():
    first, later = identity(1), identity(2)
    checking = asyncio.Event()
    release = asyncio.Event()

    async def check(batch):
        checking.set()
        await release.wait()
        return {}

    read = AsyncMock(side_effect=check)
    monitor = PreparedRunStops(read, interval=10)
    old = asyncio.create_task(monitor.wait(first))
    try:
        await asyncio.wait_for(checking.wait(), 1)
        monitor.notify(first)
        await asyncio.wait_for(old, 1)
        new = asyncio.create_task(monitor.wait(later))
        await asyncio.sleep(0)
        read.assert_awaited_once_with((first,))
        release.set()
        await asyncio.wait_for(new, 1)
        assert [call.args[0] for call in read.await_args_list] == [(first,), (later,)]
    finally:
        release.set()
        await monitor.close()


@pytest.mark.asyncio
async def test_stop_committed_before_registration_is_checked_immediately_after_inflight_batch():
    first, joined = identity(1), identity(2)
    checking = asyncio.Event()
    release = asyncio.Event()

    async def check(batch):
        checking.set()
        await release.wait()
        return {run: 60 for run in batch if run != joined}

    read = AsyncMock(side_effect=check)
    monitor = PreparedRunStops(read, interval=15)
    active = asyncio.create_task(monitor.wait(first))
    try:
        await asyncio.wait_for(checking.wait(), 1)
        monitor.notify(joined)
        waiter = asyncio.create_task(monitor.wait(joined))
        await asyncio.sleep(0)
        release.set()
        await asyncio.wait_for(waiter, 1)
        assert [call.args[0] for call in read.await_args_list] == [(first,), (joined,)]
        assert not active.done()
    finally:
        release.set()
        await monitor.close()
        await active
