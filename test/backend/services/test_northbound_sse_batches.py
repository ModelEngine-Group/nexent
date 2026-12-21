# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Northbound write boundaries, ordered delivery and subscriber lifetime."""

import asyncio
import json
from contextlib import aclosing

import pytest
from starlette.responses import StreamingResponse

from contracts.agentos import AgentResume
from infrastructure.agent_output.agentos_events import present_public_resume
from infrastructure.agent_output.northbound import SSE_HEARTBEAT, finish_chat_response, with_sse_heartbeat


def event(index, kind="model_output_deep_thinking", content="内容"):
    payload = json.dumps({"type": kind, "content": content}, ensure_ascii=False)
    return f"id: {'a' * 32}:{index}\ndata: {payload}\n\n".encode()


async def stream(chunks):
    for chunk in chunks:
        yield chunk


@pytest.mark.asyncio
async def test_replay_burst_uses_bounded_writes_and_preserves_each_cursor():
    frames = [event(i) for i in range(7, 74)]
    response = finish_chat_response(StreamingResponse(stream(frames), media_type="text/event-stream"), "req", 42)
    writes = [chunk async for chunk in response.body_iterator]
    assert writes == [b"".join(frames[i:i + 32]) for i in (0, 32, 64)]


@pytest.mark.asyncio
async def test_byte_and_frame_limits_keep_multi_event_groups_intact():
    full = event(1, content="x" * (256 * 1024 - len(event(1, content=""))))
    oversized = full.replace(b"xxx", b"xxxx", 1)
    pair = event(33) + event(34)
    prefix = [event(i) for i in range(2, 33)]
    frames = [full, *prefix, pair, oversized, event(35)]
    assert [part async for part in with_sse_heartbeat(stream(frames))] == [
        full, b"".join(prefix), pair, oversized, frames[-1],
    ]


@pytest.mark.asyncio
async def test_sparse_event_precedes_heartbeat_and_single_blocked_read_is_cancelled():
    closed = asyncio.Event()
    reads = 0

    async def source():
        nonlocal reads
        try:
            yield event(1)
            reads += 1
            await asyncio.Event().wait()
        finally:
            closed.set()

    async with aclosing(with_sse_heartbeat(source(), interval=0.02)) as body:
        assert await asyncio.wait_for(anext(body), 1) == event(1)
        assert await asyncio.wait_for(anext(body), 1) == SSE_HEARTBEAT
        assert reads == 1
    assert closed.is_set()


@pytest.mark.asyncio
@pytest.mark.parametrize("blank", ["", "  "])
async def test_first_nonempty_answer_and_controls_flush_before_following_events(blank):
    thought, empty, first, second, third, error = [
        event(1), event(2, "final_answer", blank), event(3, "final_answer"),
        event(4, "final_answer"), event(5, "final_answer"), event(6, "error"),
    ]
    terminal = b'event: agentos_terminal\ndata: {"status":"completed"}\n\n'
    created = b'data: {"type":"conversation_created","content":{"conversation_id":42}}\n\n'
    chunks = [created, thought, empty, first, second, third, error, terminal]
    assert [part async for part in with_sse_heartbeat(stream(chunks))] == [
        created, thought + empty + first, second + third + error, terminal,
    ]


@pytest.mark.asyncio
async def test_ready_bytes_are_delivered_before_reader_failure():
    async def source():
        yield event(1)
        yield event(2)
        raise RuntimeError("journal read failed")

    body = with_sse_heartbeat(source())
    assert await anext(body) == event(1) + event(2)
    with pytest.raises(RuntimeError, match="journal read failed"):
        await anext(body)


@pytest.mark.asyncio
async def test_slow_consumer_bounds_prefetch_and_close_releases_full_reader():
    closed = asyncio.Event()
    produced = []

    async def source():
        try:
            for i in range(1000):
                produced.append(i)
                yield event(i)
        finally:
            closed.set()

    async with aclosing(with_sse_heartbeat(source())) as body:
        assert await anext(body) == b"".join(event(i) for i in range(32))
        await asyncio.sleep(0)
        assert len(produced) <= 64
    assert closed.is_set()


@pytest.mark.asyncio
async def test_non_byte_chunks_keep_original_type_and_order():
    parts = [event(1), 'data: {"type":"error"}\n\n', event(2)]
    assert [part async for part in with_sse_heartbeat(stream(parts))] == parts


@pytest.mark.asyncio
async def test_disconnect_during_batch_send_closes_journal_immediately():
    closed = asyncio.Event()

    async def journal():
        try:
            for index in range(1, 33):
                yield event(index).replace(b"\ndata:", b"\nevent: agentos_observer\ndata:")
            await asyncio.Event().wait()
        finally:
            closed.set()

    async def send(message):
        if message["type"] == "http.response.body":
            assert message["body"] == b"".join(event(i) for i in range(1, 33))
            raise OSError("client disconnected")

    request = AgentResume(conversation_id=42, run_id="a" * 32)
    public = present_public_resume(
        StreamingResponse(journal()), request, "owner", sign_outputs=None, agent_core="smolagents",
    )
    response = finish_chat_response(public, "req", 42)
    with pytest.raises(OSError, match="client disconnected"):
        await response.stream_response(send)
    assert closed.is_set()
