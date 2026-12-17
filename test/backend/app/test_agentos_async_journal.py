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


@pytest.mark.parametrize("size,expected", [(0, []), (1, [1]), (31, [31]), (32, [32]), (33, [32, 1])])
async def test_batch_preserves_individual_cursors_and_one_expiry_per_commit(clients, mocker, size, expected):
    commands, _, _ = clients
    writer = agent_events.AsyncRunJournal("tenant", "user", 7, "b" * 32, retain_for_projection=True)
    await writer.start()
    batches = []
    pipeline = commands.pipeline

    def record_pipeline(*args, **kwargs):
        pipe = pipeline(*args, **kwargs)
        execute = pipe.execute

        async def record(*args, **kwargs):
            assert pipe.is_transaction
            names = [args[0] for args, _ in pipe.command_stack]
            assert names == ["XADD"] * (len(names) - 1) + ["EXPIRE"]
            batches.append(len(names) - 1)
            return await execute(*args, **kwargs)

        mocker.patch.object(pipe, "execute", record)
        return pipe

    chunks = [f"片段 {i}" for i in range(size)]
    mocker.patch.object(commands, "pipeline", side_effect=record_pipeline)
    await writer.append_batch(1, chunks)
    assert batches == expected
    assert await commands.xrange(writer.key, min="1-0") == [
        (f"{i}-0", {"kind": "chunk", "data": chunk}) for i, chunk in enumerate(chunks, 1)
    ]


async def test_batch_splits_by_utf8_size_and_keeps_oversized_frames_intact(clients, mocker):
    writer = agent_events.AsyncRunJournal("tenant", "user", 7, "b" * 32, retain_for_projection=True)
    await writer.start()
    commit = mocker.patch.object(agent_events.AsyncRunJournal, "_commit_batch", wraps=writer._commit_batch)
    limit = 256 * 1024
    full = "中" * (limit // 3)
    oversized = "x" * (limit + 1)
    frames = [full, "a", "b", oversized, "c"]
    await writer.append_batch(1, frames)
    assert [call.args for call in commit.await_args_list] == [
        (1, [full, "a"]), (3, ["b"]), (4, [oversized]), (5, ["c"]),
    ]
    await writer.repair_terminal("completed")
    _, replayed, tail = await writer.replay("2-0")
    assert [v["data"] for _, v in replayed[:-1]] == frames[2:]
    assert tail == [("6-0", {"kind": "terminal", "status": "completed"})]


@pytest.mark.parametrize("retain", [True, False])
async def test_batch_retention_and_cursor_replay_across_boundaries(clients, mocker, retain):
    commands, _, _ = clients
    mocker.patch.object(agent_events, "RUNTIME_STREAM_MAX_LEN", 4)
    writer = agent_events.AsyncRunJournal("tenant", "user", 7, "c" * 32, retain_for_projection=retain)
    await writer.start()
    with pytest.raises(ValueError, match="indices"):
        await writer.append_batch(0, ["bad"])
    await writer.append_batch(1, [str(i) for i in range(33)])
    assert await commands.xlen(writer.key) == (34 if retain else 4)
    anchor, replayed, _ = await writer.replay("31-0")
    assert anchor[0][0] == "31-0"
    assert [v["data"] for _, v in replayed] == ["31", "32"]
    await writer.repair_terminal("completed")
    await writer.repair_terminal("failed")
    assert await writer.run_state() == ("34-0", "completed", False)


@pytest.mark.parametrize("committed", [False, True])
async def test_uncertain_batch_checks_exact_contents_without_resending(clients, mocker, committed):
    commands, _, _ = clients
    writer = agent_events.AsyncRunJournal("tenant", "user", 7, "d" * 32, retain_for_projection=True)
    await writer.start()
    pipeline = type(commands.pipeline())
    execute = pipeline.execute

    async def lost_ack(pipe):
        if committed:
            await execute(pipe)
        raise redis.TimeoutError("reply lost")

    attempt = mocker.patch.object(pipeline, "execute", autospec=True, side_effect=lost_ack)
    if committed:
        await writer.append_batch(1, ["first", "second"])
    else:
        with pytest.raises(redis.TimeoutError):
            await writer.append_batch(1, ["first", "second"])
    assert attempt.await_count == 1
    assert await commands.xlen(writer.key) == (3 if committed else 1)


async def test_cancel_waits_for_inflight_commit_before_terminal_and_skips_next_batch(clients, mocker):
    commands, _, _ = clients
    writer = agent_events.AsyncRunJournal("tenant", "user", 7, "e" * 32, retain_for_projection=True)
    await writer.start()
    entered, release = asyncio.Event(), asyncio.Event()
    pipeline = type(commands.pipeline())
    execute = pipeline.execute

    async def delay(pipe):
        entered.set()
        await release.wait()
        return await execute(pipe)

    mocker.patch.object(pipeline, "execute", autospec=True, side_effect=delay)
    task = asyncio.create_task(writer.append_batch(1, ["event"] * 33))
    try:
        await asyncio.wait_for(entered.wait(), timeout=2)
        for _ in range(2):
            task.cancel()
            await asyncio.sleep(0)
            assert not task.done()
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=2)
    await writer.repair_terminal("stopped")
    assert await writer.run_state() == ("33-0", "stopped", False)


async def test_batch_does_not_append_past_a_recovered_terminal(clients, mocker):
    commands, _, _ = clients
    writer = agent_events.AsyncRunJournal("tenant", "user", 7, "f" * 32, retain_for_projection=True)
    await writer.start()
    pipeline = type(commands.pipeline())
    execute = pipeline.execute

    async def finish_concurrently(pipe):
        await writer.repair_terminal("stopped")
        return await execute(pipe)

    mocker.patch.object(pipeline, "execute", autospec=True, side_effect=finish_concurrently)
    with pytest.raises(redis.WatchError):
        await writer.append_batch(1, ["late", "must not follow the terminal"])
    assert await writer.run_state() == ("1-0", "stopped", False)
    assert await commands.xlen(writer.key) == 2


async def test_batch_rejects_conflicting_prefix_and_expired_journal(clients):
    commands, _, _ = clients
    writer = agent_events.AsyncRunJournal("tenant", "user", 7, "f" * 32, retain_for_projection=True)
    await writer.start()
    await writer.append(1, "committed")
    with pytest.raises(redis.ResponseError):
        await writer.append_batch(1, ["conflict", "suffix"])
    assert await commands.xlen(writer.key) == 2
    await commands.delete(writer.key)
    with pytest.raises(redis.ResponseError):
        await writer.append_batch(2, ["a", "b"])
    assert not await commands.exists(writer.key)
    with pytest.raises(redis.ResponseError):
        await writer.append(3, "orphan")
    assert not await commands.exists(writer.key)
    with pytest.raises(TypeError, match="sequence"):
        await writer.append_batch(1, "not a list")
