# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import asyncio
from types import SimpleNamespace

import fakeredis
import pytest
import redis
from redis.asyncio import BlockingConnectionPool

from infrastructure.redis import agent_events


@pytest.fixture
async def clients(mocker):
    server = fakeredis.FakeServer()
    commands = fakeredis.FakeAsyncRedis(server=server, decode_responses=True)
    readers = fakeredis.FakeAsyncRedis(server=server, decode_responses=True)
    sync = fakeredis.FakeRedis(server=server, decode_responses=True)
    mocker.patch.object(agent_events, "RUNTIME_STATE_REDIS_URL", "redis://test")
    follower = agent_events.JournalFollower()
    mocker.patch.object(agent_events, "journal_follower", follower)
    follower._commands, follower._client = commands, readers
    mocker.patch.object(agent_events, "runtime_state_service", SimpleNamespace(client=sync))
    with sync:
        try:
            yield commands, readers, sync
        finally:
            await follower.close()


async def test_projection_journal_interoperates_with_synchronous_recovery(clients):
    commands, _, _ = clients
    run = ("tenant", "user", 7, "a" * 32)
    writer = agent_events.AsyncRunJournal(*run, retain_for_projection=True)
    recovery = agent_events.RunJournal(*run)
    await writer.start()
    await writer.append(1, "answer")
    assert recovery.replay(agent_events.START)[1] == [("1-0", {"kind": "chunk", "data": "answer"})]
    assert await writer.run_state(request_stop=True) == ("1-0", "running", True)
    assert recovery.is_stop_requested()
    recovery.repair_terminal("completed")
    await writer.repair_terminal("failed")
    anchor, pending, tail = await writer.replay("1-0")
    assert anchor == [("1-0", {"kind": "chunk", "data": "answer"})]
    assert pending == tail == [("2-0", {"kind": "terminal", "status": "completed"})]
    assert await writer.run_state() == ("2-0", "completed", False)
    assert await commands.ttl(writer.key) > agent_events.RUNTIME_COMPLETED_TTL_SECONDS
    await writer.acknowledge_projection()
    assert 0 < await commands.ttl(writer.key) <= agent_events.RUNTIME_COMPLETED_TTL_SECONDS
    await commands.delete(writer.key)
    await writer.repair_terminal("stopped")
    assert await writer.run_state() is None


async def test_blocked_reader_allows_writes_and_cancellation(clients, mocker):
    commands, readers, _ = clients
    journal = agent_events.AsyncRunJournal("tenant", "user", 7, "a" * 32)
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def hold_read(*_args, **_kwargs):
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    read = mocker.patch.object(readers, "xread", side_effect=hold_read)
    mocker.patch.object(commands, "xread", side_effect=AssertionError("reader borrowed a command connection"))
    await journal.start()
    subscription = asyncio.create_task(journal.wait(agent_events.START))
    try:
        await asyncio.wait_for(started.wait(), timeout=1)
        await asyncio.wait_for(journal.append(1, "output"), timeout=1)
        assert not subscription.done()
    finally:
        subscription.cancel()
        with pytest.raises(asyncio.CancelledError):
            await subscription
    assert cancelled.is_set()
    read.assert_called_once_with({journal.key: agent_events.START}, count=100, block=1000)
    _, entries, _ = await journal.replay(agent_events.START)
    assert entries == [("1-0", {"kind": "chunk", "data": "output"})]


async def test_journal_pool_limits_and_lifespan_cleanup(mocker):
    mocker.patch.object(agent_events, "RUNTIME_STATE_REDIS_URL", "redis://localhost")
    mocker.patch.object(agent_events, "RUNTIME_AGENT_THREAD_MAX_WORKERS", 7)
    clients = agent_events.JournalFollower()
    commands = clients.commands.connection_pool
    readers = clients.readers.connection_pool
    assert isinstance(commands, BlockingConnectionPool)
    assert readers is not commands and commands.max_connections == 7
    assert readers.max_connections > 200
    close_readers = mocker.patch.object(readers, "disconnect", wraps=readers.disconnect)
    close_commands = mocker.patch.object(commands, "disconnect", wraps=commands.disconnect)
    await clients.close()
    await clients.close()
    close_readers.assert_awaited_once()
    close_commands.assert_awaited_once()


async def test_async_repair_preserves_terminal_error_code(clients):
    run = agent_events.AsyncRunJournal("tenant", "user", 7, "b" * 32)
    await run.start()
    await run.repair_terminal("failed", error_code="THREAD_POOL_QUEUE_TIMEOUT")
    await run.repair_terminal("completed")
    _, pending, tail = await run.replay(agent_events.START)
    assert pending == tail == [("1-0", {
        "kind": "terminal", "status": "failed", "error_code": "THREAD_POOL_QUEUE_TIMEOUT",
    })]


async def test_journal_connections_share_driver_metadata_without_version_lookups(mocker):
    pytest.importorskip("redis.driver_info")
    mocker.patch.object(agent_events, "RUNTIME_STATE_REDIS_URL", "redis://localhost")
    clients = agent_events.JournalFollower()
    try:
        lookup = mocker.patch.object(redis.utils, "get_lib_version", wraps=redis.utils.get_lib_version)
        connections = [
            client.connection_pool.make_connection()
            for client in (clients.commands, clients.readers)
            for _ in range(3)
        ]
        lookup.assert_not_called()
        info = connections[0].driver_info
        assert info is not None and info.lib_version
        assert all(connection.driver_info is info for connection in connections)
    finally:
        await clients.close()
