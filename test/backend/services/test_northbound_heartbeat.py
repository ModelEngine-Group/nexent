# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Unit coverage for the public northbound SSE heartbeat."""

import asyncio
from contextlib import aclosing
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from starlette.responses import StreamingResponse

from management.services.northbound import service as northbound


CURSOR = f"{'a' * 32}:5"
HEARTBEAT = b": keep-alive\n\n"
EVENT = b'id: ' + CURSOR.encode() + b'\ndata: {"type":"final_answer","content":"done"}\n\n'


@pytest.fixture
def upstream(mocker):
    mocker.patch.object(northbound, "check_and_consume_rate_limit", new_callable=AsyncMock)
    return mocker.patch.object(northbound, "forward_conversation_resume", new_callable=AsyncMock)


async def resume(upstream, source, *, status=200, media_type="text/event-stream"):
    upstream.return_value = StreamingResponse(source, status_code=status, media_type=media_type)
    actor = SimpleNamespace(user_id="user", tenant_id="tenant", request_id="request")
    return await northbound.resume_streaming_chat(actor, 42, CURSOR)


@pytest.mark.asyncio
async def test_idle_heartbeats_leave_one_read_pending_and_keep_the_original_event(mocker, upstream):
    mocker.patch.object(northbound, "_SSE_HEARTBEAT_INTERVAL_SECONDS", 0.01, create=True)
    release = asyncio.Event()
    reads = 0

    async def source():
        nonlocal reads
        reads += 1
        await release.wait()
        yield EVENT

    response = await resume(upstream, source())
    async with aclosing(response.body_iterator) as body:
        assert await asyncio.wait_for(anext(body), 1) == HEARTBEAT
        assert await asyncio.wait_for(anext(body), 1) == HEARTBEAT
        assert reads == 1
        release.set()
        assert await asyncio.wait_for(anext(body), 1) == EVENT
        with pytest.raises(StopAsyncIteration):
            await anext(body)


@pytest.mark.asyncio
async def test_ready_events_and_upstream_failure_end_without_heartbeat(upstream):
    async def source():
        yield EVENT
        raise RuntimeError("upstream read failed")

    response = await resume(upstream, source())
    assert await anext(response.body_iterator) == EVENT
    with pytest.raises(RuntimeError, match="upstream read failed"):
        await anext(response.body_iterator)
    with pytest.raises(StopAsyncIteration):
        await anext(response.body_iterator)


@pytest.mark.asyncio
async def test_closing_after_heartbeat_cancels_the_pending_read(mocker, upstream):
    mocker.patch.object(northbound, "_SSE_HEARTBEAT_INTERVAL_SECONDS", 0.01, create=True)
    closed = asyncio.Event()

    async def source():
        try:
            await asyncio.Event().wait()
            yield EVENT
        finally:
            closed.set()

    response = await resume(upstream, source())
    async with aclosing(response.body_iterator) as body:
        assert await asyncio.wait_for(anext(body), 1) == HEARTBEAT

    assert closed.is_set()


@pytest.mark.asyncio
@pytest.mark.parametrize(("status", "media_type"), [(409, "text/event-stream"), (200, "application/json")])
async def test_other_responses_keep_the_original_body(upstream, status, media_type):
    async def source():
        yield EVENT

    body = source()
    response = await resume(upstream, body, status=status, media_type=media_type)

    assert response.status_code == status
    assert response.body_iterator is body
    assert [chunk async for chunk in response.body_iterator] == [EVENT]
