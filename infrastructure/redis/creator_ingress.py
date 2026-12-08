# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Scoped transport of authorized creator input and Runtime observer frames."""

import asyncio
import hashlib
import json
from contextlib import asynccontextmanager

from redis.asyncio import Redis

from contracts.constants.environment import AGENTOS_STREAM_OPEN_TIMEOUT_SECONDS, REDIS_BACKEND_URL, RUNTIME_RUN_TTL_SECONDS
from contracts.creator_ingress import PREPARED_CREATOR
from contracts.errors.exceptions import RuntimeCoordinationUnavailableError


@asynccontextmanager
async def creator_stream_bus(bridge_id, actor):
    if not REDIS_BACKEND_URL:
        raise RuntimeCoordinationUnavailableError("Creator Runtime coordination is unavailable")
    scope = json.dumps([actor.tenant_id, actor.user_id, bridge_id]).encode()
    key = "nexent:creator-ingress:" + hashlib.sha256(scope).hexdigest()
    async with Redis.from_url(REDIS_BACKEND_URL) as redis:
        yield CreatorStreamBus(redis, key)


class CreatorStreamBus:
    def __init__(self, redis, key):
        self.redis = redis
        self.plan = key + ":plan"
        self.observer = key + ":observer"
        self.closed = key + ":closed"
        self.writer = key + ":writer"

    async def mark_writer(self, *, preparing=False):
        ttl = max(30, int(AGENTOS_STREAM_OPEN_TIMEOUT_SECONDS) + 5) if preparing else 30
        await self.redis.set(self.writer, "1", ex=ttl)

    async def publish_plan(self, snapshot):
        if not await self.redis.set(self.plan, snapshot.model_dump_json(), nx=True, ex=RUNTIME_RUN_TTL_SECONDS):
            raise RuntimeCoordinationUnavailableError("Creator Runtime plan already exists")

    async def wait_for_plan(self):
        while not await self.is_closed():
            # The Runtime ingress that owns this response claims the snapshot once.
            payload = await self.redis.getdel(self.plan)
            if payload is not None:
                return PREPARED_CREATOR.validate_json(payload)
            await asyncio.sleep(0.1)
        return None

    async def publish(self, frame: bytes | str):
        pipeline = self.redis.pipeline()
        pipeline.xadd(self.observer, {"frame": frame})
        pipeline.expire(self.observer, RUNTIME_RUN_TTL_SECONDS)
        await pipeline.execute()

    async def read_observer(self):
        cursor = "0-0"
        while not await self.is_closed():
            if not await self.redis.exists(self.writer):
                raise RuntimeCoordinationUnavailableError("Creator Runtime observer lease expired")
            streams = await self.redis.xread({self.observer: cursor}, count=64, block=500)
            for _, entries in streams:
                for cursor, data in entries:
                    frame = data[b"frame"]
                    if not frame:
                        return
                    yield frame

    async def stop(self):
        pipeline = self.redis.pipeline()
        pipeline.set(self.closed, "1", ex=RUNTIME_RUN_TTL_SECONDS)
        pipeline.delete(self.plan, self.observer, self.writer)
        await pipeline.execute()

    async def is_closed(self):
        return bool(await self.redis.exists(self.closed))
