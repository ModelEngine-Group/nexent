# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Run-scoped output retention for the AgentOS compatibility producer."""

import asyncio
import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass

import redis
from redis.asyncio import BlockingConnectionPool, Redis

from contracts.constants.environment import (
    RUNTIME_AGENT_THREAD_MAX_WORKERS, RUNTIME_COMPLETED_TTL_SECONDS, RUNTIME_STATE_REDIS_URL,
    RUNTIME_STREAM_MAX_LEN, RUNTIME_STREAM_TTL_SECONDS,
)
from infrastructure.redis.run_state import runtime_state_service

START = "0-1"
JOURNAL_BATCH_SIZE = 32
JOURNAL_BATCH_BYTES = 256 * 1024

# Avoid repeated package metadata reads on the event loop when new sockets are opened.
_JOURNAL_DRIVER_OPTIONS = {"driver_info": redis.DriverInfo()} if hasattr(redis, "DriverInfo") else {}


class JournalWriteCancelled(asyncio.CancelledError):
    """Cancellation delivered after a confirmed batch, possibly before the next one."""

    def __init__(self, last_index: int):
        super().__init__()
        self.last_index = last_index


class JournalFollower:
    """Keep blocking stream subscriptions separate from short journal commands."""

    def __init__(self):
        self._client = None
        self._commands = None

    @property
    def commands(self) -> Redis:
        if self._commands is None:
            pool = BlockingConnectionPool.from_url(
                RUNTIME_STATE_REDIS_URL, max_connections=RUNTIME_AGENT_THREAD_MAX_WORKERS,
                timeout=5, socket_connect_timeout=5, socket_timeout=5, decode_responses=True,
                **_JOURNAL_DRIVER_OPTIONS,
            )
            self._commands = Redis.from_pool(pool)
        return self._commands

    @property
    def readers(self) -> Redis:
        if self._client is None:
            self._client = Redis.from_url(
                RUNTIME_STATE_REDIS_URL, decode_responses=True, socket_connect_timeout=5, socket_timeout=5,
                **_JOURNAL_DRIVER_OPTIONS,
            )
        return self._client

    async def wait(self, key: str, after_id: str):
        response = await self.readers.xread({key: after_id}, count=100, block=1000)
        if response:
            return response[0][1]
        return [] if await self.commands.exists(key) else None

    async def close(self):
        readers, self._client = self._client, None
        commands, self._commands = self._commands, None
        try:
            if readers is not None:
                await readers.aclose()
        finally:
            if commands is not None:
                await commands.aclose()


journal_follower = JournalFollower()

# Check the retained tail and set the flag atomically with respect to terminal writes.
_RUN_STATE_SCRIPT = """
local tail = redis.call('XREVRANGE', KEYS[1], '+', '-', 'COUNT', 1)
if #tail == 0 then
    return nil
end
local fields = tail[1][2]
local status = 'running'
local terminal = false
for i = 1, #fields, 2 do
    if fields[i] == 'kind' then
        terminal = fields[i + 1] == 'terminal'
        if fields[i + 1] == 'start' then
            status = 'starting'
        end
    elseif fields[i] == 'status' then
        status = fields[i + 1]
    end
end
if terminal then
    return {tail[1][1], status, 0}
end
if ARGV[1] == 'stop' then
    redis.call('SET', KEYS[2], '1', 'EX', ARGV[2], 'NX')
end
return {tail[1][1], status, redis.call('EXISTS', KEYS[2])}
"""


# Finish an existing journal exactly once; never reconstruct expired output.
_REPAIR_TERMINAL_SCRIPT = """
local tail = redis.call('XREVRANGE', KEYS[1], '+', '-', 'COUNT', 1)
if #tail == 0 then return end
local fields = tail[1][2]
for i = 1, #fields, 2 do
    if fields[i] == 'kind' and fields[i + 1] == 'terminal' then return end
end
local index = tonumber(string.match(tail[1][1], '^%d+'))
local next_id = string.format('%.0f-0', index + 1)
local terminal = {'kind', 'terminal', 'status', ARGV[1]}
if ARGV[6] ~= '' then
    terminal[#terminal + 1] = 'error_code'
    terminal[#terminal + 1] = ARGV[6]
end
local head = redis.call('XRANGE', KEYS[1], ARGV[4], ARGV[4], 'COUNT', 1)
if #head ~= 0 then
    local start_fields = head[1][2]
    for i = 1, #start_fields, 2 do
        if start_fields[i] == 'retention' and start_fields[i + 1] == 'projection' then
            redis.call('XADD', KEYS[1], next_id, unpack(terminal))
            redis.call('EXPIRE', KEYS[1], ARGV[5])
            return
        end
    end
end
redis.call('XADD', KEYS[1], 'MAXLEN', '=', ARGV[2], next_id, unpack(terminal))
redis.call('EXPIRE', KEYS[1], ARGV[3])
"""

# Repeated acknowledgments cannot extend retention or affect an active log.
_ACKNOWLEDGE_PROJECTION_SCRIPT = """
local tail = redis.call('XREVRANGE', KEYS[1], '+', '-', 'COUNT', 1)
if #tail == 0 then return end
local fields = tail[1][2]
for i = 1, #fields, 2 do
    if fields[i] == 'kind' and fields[i + 1] == 'terminal' then
        if redis.call('TTL', KEYS[1]) > tonumber(ARGV[1]) then
            redis.call('EXPIRE', KEYS[1], ARGV[1])
        end
        return
    end
end
"""


@dataclass(frozen=True)
class JournalScope:
    tenant_id: str
    user_id: str
    conversation_id: int
    run_id: str
    retain_for_projection: bool = False

    @property
    def key(self) -> str:
        scope = json.dumps([self.tenant_id, self.user_id, self.conversation_id, self.run_id])
        return "runtime:agentos:events:" + hashlib.sha256(scope.encode()).hexdigest()

    @property
    def cancel_key(self) -> str:
        return f"{self.key}:cancel"

    async def wait(self, after_id):
        return await journal_follower.wait(self.key, after_id)

    def start_fields(self):
        fields = {"kind": "start"}
        if self.retain_for_projection:
            fields["retention"] = "projection"
        return fields

    def queue_event(self, pipe, redis_id, fields, *, require_existing=False):
        maxlen = None if self.retain_for_projection else max(1, RUNTIME_STREAM_MAX_LEN)
        pipe.xadd(self.key, fields, id=redis_id, maxlen=maxlen, approximate=False, nomkstream=require_existing)

    def queue_append(self, pipe, redis_id, fields, ttl):
        self.queue_event(pipe, redis_id, fields)
        pipe.expire(self.key, max(1, ttl))

    def queue_replay(self, pipe, after_id):
        pipe.xrange(self.key, min=after_id, max=after_id, count=1)
        pipe.xrange(self.key, min=f"({after_id}", count=100)
        pipe.xrevrange(self.key, count=1)

    def state_command(self, request_stop):
        return (_RUN_STATE_SCRIPT, 2, self.key, self.cancel_key,
                "stop" if request_stop else "inspect", max(1, RUNTIME_STREAM_TTL_SECONDS))

    def repair_command(self, status, error_code):
        return (_REPAIR_TERMINAL_SCRIPT, 1, self.key, status, max(1, RUNTIME_STREAM_MAX_LEN),
                max(1, RUNTIME_COMPLETED_TTL_SECONDS), START, max(1, RUNTIME_STREAM_TTL_SECONDS), error_code)

    def acknowledge_command(self):
        return (_ACKNOWLEDGE_PROJECTION_SCRIPT, 1, self.key, max(1, RUNTIME_COMPLETED_TTL_SECONDS))


def decode_run_state(state):
    if state is None:
        return None
    event_id, status, cancellation_requested = state
    return event_id, status, bool(cancellation_requested)


class RunJournal(JournalScope):
    """Synchronous journal for recovery and compatibility callers."""

    def _append(self, redis_id, fields, ttl):
        with runtime_state_service.client.pipeline() as pipe:
            self.queue_append(pipe, redis_id, fields, ttl)
            pipe.execute()

    def start(self) -> None:
        self._append(START, self.start_fields(), RUNTIME_STREAM_TTL_SECONDS)

    def append(self, index: int, chunk: str) -> None:
        self._append(f"{index}-0", {"kind": "chunk", "data": chunk}, RUNTIME_STREAM_TTL_SECONDS)

    def finish(self, index: int, status: str) -> None:
        ttl = RUNTIME_STREAM_TTL_SECONDS if self.retain_for_projection else RUNTIME_COMPLETED_TTL_SECONDS
        self._append(f"{index}-0", {"kind": "terminal", "status": status}, ttl)

    def run_state(self, request_stop: bool = False) -> tuple[str, str, bool] | None:
        return decode_run_state(runtime_state_service.client.eval(*self.state_command(request_stop)))

    def is_stop_requested(self) -> bool:
        return bool(runtime_state_service.client.exists(self.cancel_key))

    def repair_terminal(self, status: str, *, error_code: str = "") -> None:
        runtime_state_service.client.eval(*self.repair_command(status, error_code))

    def acknowledge_projection(self) -> None:
        runtime_state_service.client.eval(*self.acknowledge_command())

    def replay(self, after_id):
        with runtime_state_service.client.pipeline() as pipe:
            self.queue_replay(pipe, after_id)
            return tuple(pipe.execute())

class AsyncRunJournal(JournalScope):
    """Runtime journal using the same Redis wire format as synchronous recovery."""

    async def _append(self, redis_id, fields, ttl):
        async with journal_follower.commands.pipeline() as pipe:
            self.queue_append(pipe, redis_id, fields, ttl)
            await pipe.execute()

    async def start(self):
        await self._append(START, self.start_fields(), RUNTIME_STREAM_TTL_SECONDS)

    async def append(self, index: int, chunk: str):
        await self.append_batch(index, [chunk])

    async def append_batch(self, first_index: int, chunks: Sequence[str]) -> None:
        """Commit ready frames in order without waiting for another observer message."""
        if isinstance(chunks, (str, bytes)):
            raise TypeError("Expected a sequence of frames")
        if first_index < 1:
            raise ValueError("Journal event indices start at one")
        start = size = 0
        for offset, chunk in enumerate(chunks):
            length = len(chunk.encode("utf-8"))
            if offset > start and (offset - start >= JOURNAL_BATCH_SIZE or size + length > JOURNAL_BATCH_BYTES):
                await self._commit_batch(first_index + start, chunks[start:offset])
                start, size = offset, 0
            size += length
        if start < len(chunks):
            await self._commit_batch(first_index + start, chunks[start:])

    async def _commit_batch(self, first_index: int, chunks: Sequence[str]) -> None:
        # A stopped producer must not publish its terminal ahead of an in-flight EXEC.
        commit = asyncio.create_task(self._execute_batch(first_index, chunks))
        cancelled = False
        while not commit.done():
            try:
                await asyncio.shield(commit)
            except asyncio.CancelledError:
                cancelled = True
        commit.result()
        if cancelled:
            raise JournalWriteCancelled(first_index + len(chunks) - 1)

    async def _execute_batch(self, first_index: int, chunks: Sequence[str]) -> None:
        commands = journal_follower.commands
        key = self.key
        try:
            async with commands.pipeline(transaction=True) as pipe:
                if len(chunks) > 1:
                    # MULTI does not roll back later XADDs if the first ID collides
                    # with a terminal written by recovery. Fence the whole batch.
                    await pipe.watch(key)
                    tail = await pipe.xrevrange(key, count=1)
                    previous = START if first_index == 1 else f"{first_index - 1}-0"
                    if not tail or tail[0][0] != previous or tail[0][1]["kind"] == "terminal":
                        raise redis.ResponseError("Unexpected journal tail before batch")
                    pipe.multi()
                for index, chunk in enumerate(chunks, first_index):
                    self.queue_event(pipe, f"{index}-0", {"kind": "chunk", "data": chunk}, require_existing=True)
                pipe.expire(key, max(1, RUNTIME_STREAM_TTL_SECONDS))
                results = await pipe.execute()
                if not all(results):
                    raise redis.ResponseError("Journal expired before append")
        except (redis.ConnectionError, redis.TimeoutError, redis.WatchError, redis.ResponseError):
            # EXEC may have succeeded before the connection dropped. Never resend
            # an uncertain suffix or accept a conflicting terminal as a chunk.
            tail = await commands.xrevrange(key, count=len(chunks))
            expected = [(f"{i}-0", {"kind": "chunk", "data": data})
                        for i, data in enumerate(chunks, first_index)]
            if tail[::-1] != expected:
                raise

    async def repair_terminal(self, status: str, *, error_code: str = ""):
        await journal_follower.commands.eval(*self.repair_command(status, error_code))

    async def acknowledge_projection(self):
        await journal_follower.commands.eval(*self.acknowledge_command())

    async def run_state(self, request_stop: bool = False) -> tuple[str, str, bool] | None:
        return decode_run_state(await journal_follower.commands.eval(*self.state_command(request_stop)))

    async def replay(self, after_id):
        async with journal_follower.commands.pipeline() as pipe:
            self.queue_replay(pipe, after_id)
            return tuple(await pipe.execute())
