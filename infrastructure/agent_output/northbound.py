# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Northbound SSE heartbeat and response headers shared by both ingress paths."""

import asyncio
import json
from contextlib import aclosing
from http import HTTPStatus

from anyio import CancelScope
from starlette.responses import Response, StreamingResponse

SSE_HEARTBEAT = b": keep-alive\n\n"
_MAX_BATCH_FRAMES = 32
_MAX_BATCH_BYTES = 256 * 1024


def _has_answer(chunk: bytes) -> bool:
    """Recognize the first nonempty answer without decoding ordinary deltas."""
    if b'"final_answer"' not in chunk:
        return False
    for line in chunk.splitlines():
        if line.startswith(b"data:"):
            try:
                event = json.loads(line[5:])
            except ValueError:
                continue
            if not isinstance(event, dict) or event.get("type") != "final_answer":
                continue
            content = event.get("content")
            if event.get("answer_phase") == "complete" or (isinstance(content, str) and content.strip()):
                return True
    return False


async def with_sse_heartbeat(source, *, interval: float = 30.0):
    """Drain ready public events in bounded writes and keep one reader across idle intervals."""
    events = aiter(source)
    ready = asyncio.Event()
    drained = asyncio.Event()
    batch = []
    size = frames = 0

    async def read():
        nonlocal size, frames
        answered = False
        try:
            async for chunk in events:
                # A cursor group may contain multiple frames. Never split it.
                complete = isinstance(chunk, bytes) and chunk.endswith(b"\n\n")
                count = chunk.count(b"\n\n") if complete else 1
                if batch and (
                    not complete or frames + count > _MAX_BATCH_FRAMES or size + len(chunk) > _MAX_BATCH_BYTES
                ):
                    await drained.wait()
                batch.append(chunk)
                frames += count
                size += len(chunk)
                drained.clear()
                # Wake the writer immediately. Never start a timer to fill a batch.
                ready.set()
                first_answer = complete and not answered and _has_answer(chunk)
                answered = answered or first_answer
                if (
                    not complete or first_answer or frames >= _MAX_BATCH_FRAMES or size >= _MAX_BATCH_BYTES
                    or b'"conversation_created"' in chunk or b'"error"' in chunk or b"event: agentos_" in chunk
                ):
                    await drained.wait()
        finally:
            ready.set()

    reader = asyncio.create_task(read())
    try:
        while batch or not reader.done():
            if not batch:
                try:
                    async with asyncio.timeout(interval):
                        await ready.wait()
                except TimeoutError:
                    if not batch and not reader.done():
                        yield SSE_HEARTBEAT
                    continue
            if not batch:
                break
            chunk = batch[0] if len(batch) == 1 else b"".join(batch)
            batch.clear()
            size = frames = 0
            ready.clear()
            drained.set()
            yield chunk
        # Deliver any buffered events before propagating a source exception.
        await reader
    finally:
        with CancelScope(shield=True):
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)
            close = getattr(events, "aclose", None)
            if close is not None:
                await close()


def announce_chat_creation(response: Response, conversation_id: int) -> None:
    if not isinstance(response, StreamingResponse) or response.status_code >= 400:
        return
    source = response.body_iterator

    async def events():
        async with aclosing(source) as stream:
            payload = {"type": "conversation_created", "content": {"conversation_id": conversation_id}}
            yield ("data: " + json.dumps(payload, ensure_ascii=False) + "\n\n").encode()
            async for chunk in stream:
                yield chunk

    response.body_iterator = events()


def finish_chat_response(
    response: Response, request_id: str, conversation_id: int, *, heartbeat=with_sse_heartbeat,
) -> Response:
    response.headers["X-Request-Id"] = request_id
    response.headers["conversation_id"] = str(conversation_id)
    response.headers["X-Accel-Buffering"] = "no"
    media_type = response.headers.get("content-type", "").partition(";")[0].strip().lower()
    if isinstance(response, StreamingResponse) and response.status_code == HTTPStatus.OK and media_type == "text/event-stream":
        del response.headers["content-length"]
        response.body_iterator = heartbeat(response.body_iterator)
    return response
