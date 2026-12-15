# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Run-scoped output retention for the AgentOS compatibility producer."""

import hashlib
import json
from dataclasses import dataclass

from redis.asyncio import Redis

from contracts.constants.environment import (
    RUNTIME_COMPLETED_TTL_SECONDS,
    RUNTIME_STATE_REDIS_URL,
    RUNTIME_STREAM_MAX_LEN,
    RUNTIME_STREAM_TTL_SECONDS,
)
from infrastructure.redis.run_state import runtime_state_service

START = "0-1"


class JournalFollower:
    """Own the Redis pool used by Runtime's blocking stream reads."""

    def __init__(self):
        self._client = None

    async def wait(self, key: str, after_id: str):
        if self._client is None:
            self._client = Redis.from_url(
                RUNTIME_STATE_REDIS_URL, decode_responses=True, socket_connect_timeout=5, socket_timeout=5,
            )
        response = await self._client.xread({key: after_id}, count=100, block=1000)
        if response:
            return response[0][1]
        return [] if await self._client.exists(key) else None

    async def close(self):
        if self._client is not None:
            client, self._client = self._client, None
            await client.aclose()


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


@dataclass(frozen=True)
class RunJournal:
    tenant_id: str
    user_id: str
    conversation_id: int
    run_id: str
    retain_for_projection: bool = False

    @property
    def key(self) -> str:
        scope = json.dumps([self.tenant_id, self.user_id, self.conversation_id, self.run_id])
        return "runtime:agentos:events:" + hashlib.sha256(scope.encode()).hexdigest()

    def _append(self, redis_id, fields, ttl):
        maxlen = None if self.retain_for_projection else max(1, RUNTIME_STREAM_MAX_LEN)
        with runtime_state_service.client.pipeline() as pipe:
            pipe.xadd(self.key, fields, id=redis_id, maxlen=maxlen, approximate=False)
            pipe.expire(self.key, max(1, ttl))
            pipe.execute()

    def start(self) -> None:
        fields = {"kind": "start"}
        if self.retain_for_projection:
            fields["retention"] = "projection"
        self._append(START, fields, RUNTIME_STREAM_TTL_SECONDS)

    def append(self, index: int, chunk: str) -> None:
        self._append(f"{index}-0", {"kind": "chunk", "data": chunk}, RUNTIME_STREAM_TTL_SECONDS)

    def finish(self, index: int, status: str) -> None:
        ttl = RUNTIME_STREAM_TTL_SECONDS if self.retain_for_projection else RUNTIME_COMPLETED_TTL_SECONDS
        self._append(f"{index}-0", {"kind": "terminal", "status": status}, ttl)

    @property
    def cancel_key(self) -> str:
        return f"{self.key}:cancel"

    def run_state(self, request_stop: bool = False) -> tuple[str, str, bool] | None:
        state = runtime_state_service.client.eval(
            _RUN_STATE_SCRIPT, 2, self.key, self.cancel_key,
            "stop" if request_stop else "inspect", max(1, RUNTIME_STREAM_TTL_SECONDS),
        )
        if state is None:
            return None
        event_id, status, cancellation_requested = state
        return event_id, status, bool(cancellation_requested)

    def is_stop_requested(self) -> bool:
        return bool(runtime_state_service.client.exists(self.cancel_key))

    def repair_terminal(self, status: str, *, error_code: str = "") -> None:
        # Finish an existing journal exactly once; never reconstruct expired output.
        runtime_state_service.client.eval(
            """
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
            """,
            1, self.key, status, max(1, RUNTIME_STREAM_MAX_LEN), max(1, RUNTIME_COMPLETED_TTL_SECONDS),
            START, max(1, RUNTIME_STREAM_TTL_SECONDS), error_code,
        )

    def acknowledge_projection(self) -> None:
        # Keep the full replay available during the normal post-completion window.
        # Repeated acknowledgments cannot extend it, and active logs are unaffected.
        runtime_state_service.client.eval(
            """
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
            """,
            1, self.key, max(1, RUNTIME_COMPLETED_TTL_SECONDS),
        )

    def replay(self, after_id):
        with runtime_state_service.client.pipeline() as pipe:
            pipe.xrange(self.key, min=after_id, max=after_id, count=1)
            pipe.xrange(self.key, min=f"({after_id}", count=100)
            pipe.xrevrange(self.key, count=1)
            return tuple(pipe.execute())

    async def wait(self, after_id):
        return await journal_follower.wait(self.key, after_id)
