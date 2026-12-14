# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Merge run-scoped retrieval progress into a Creator observer stream."""

import asyncio
import json
from contextlib import aclosing

from anyio import CancelScope
from nexent.core.concurrency import run_blocking
from nexent.monitor import agent_monitoring_context, get_agent_monitoring_context

from contracts.agentos import CreatorTrajectoryScope, PreparedAgentCreatorRun, PreparedCreatorRun, PreparedSkillCreatorRun


async def with_creator_progress(frames, scope, *, owner):
    if scope is None:
        async with aclosing(frames):
            async for frame in frames:
                yield frame
        return

    from infrastructure.redis.nl2agent_retrieval_progress import clear_progress, read_progress

    # The source may open a context manager that uses ContextVar tokens. Keep
    # its iteration and close in the same task while retrieval polling proceeds.
    queue = asyncio.Queue(maxsize=1)

    async def observe():
        async with aclosing(frames):
            async for frame in frames:
                await queue.put(frame)

    observer = asyncio.create_task(observe())
    pending = None
    sequence = 0
    try:
        while True:
            if pending is None:
                pending = asyncio.create_task(queue.get())
            await asyncio.wait({observer, pending}, timeout=0.3, return_when=asyncio.FIRST_COMPLETED)
            events = await run_blocking(
                "nl2agent-read-retrieval-progress", read_progress, scope, sequence,
                lane="control-io", owner=owner,
            )
            for event in events:
                sequence = event["sequence"]
                yield ("data: " + json.dumps({"type": "nl2a_state", "content": json.dumps(event)})).encode()
            if pending.done():
                frame = pending.result()
                pending = None
                yield frame
            elif observer.done() and queue.empty():
                await observer
                return
    finally:
        observer.cancel()
        if pending is not None:
            pending.cancel()
        with CancelScope(shield=True):
            await asyncio.gather(*(task for task in (observer, pending) if task is not None), return_exceptions=True)
            await run_blocking("nl2agent-clear-retrieval-progress", clear_progress, scope,
                               lane="control-io", owner=owner)


class CreatorStream:
    """Bind saved identity around runtime advances without coupling HTTP lifetime."""

    def __init__(self, stream, metadata):
        self._runtime = stream
        self._metadata = metadata
        self._closed = False

    async def __aiter__(self):
        try:
            while True:
                try:
                    event = await self.__anext__()
                except StopAsyncIteration:
                    return
                yield event
        finally:
            await self.aclose()

    async def __anext__(self):
        if self._closed:
            raise StopAsyncIteration
        try:
            with agent_monitoring_context(self._metadata):
                return await anext(self._runtime)
        except BaseException:
            await self.aclose()
            raise

    async def aclose(self):
        if self._closed:
            return
        self._closed = True
        with agent_monitoring_context(self._metadata):
            await self._runtime.aclose()


def bind_creator_trajectory(
    payload: PreparedSkillCreatorRun | PreparedAgentCreatorRun, user_id: str, tenant_id: str,
) -> PreparedSkillCreatorRun | PreparedAgentCreatorRun:
    """Bind the history receipt that owns this generation's observations."""
    if isinstance(payload, PreparedCreatorRun):
        scope = None
        metadata = get_agent_monitoring_context()
        if (
            metadata is not None
            and payload.system_agent is not None
            and metadata.conversation_id is not None
            and metadata.is_debug is False
            and metadata.user_id == user_id
            and metadata.tenant_id == tenant_id
            and metadata.agent_id == payload.system_agent.agent_id
            and metadata.extra_metadata.get("creator_mode") == payload.mode
        ):
            source_id = metadata.extra_metadata.get("trajectory_source_message_id")
            scope = CreatorTrajectoryScope(
                conversation_id=metadata.conversation_id,
                source_message_id=int(source_id) if source_id is not None else None,
            )
        payload = payload.model_copy(update={"trajectory": scope})
    return payload
