# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Northbound SSE heartbeat and response headers shared by both ingress paths."""

import asyncio
import json
from contextlib import aclosing
from http import HTTPStatus

from anyio import CancelScope
from starlette.responses import Response, StreamingResponse

SSE_HEARTBEAT = b": keep-alive\n\n"


async def with_sse_heartbeat(source, *, interval: float = 30.0):
    """Send SSE comments while waiting for complete public event chunks."""
    events = aiter(source)
    pending = None
    try:
        while True:
            if pending is None:
                pending = asyncio.ensure_future(anext(events))
            # A timeout leaves the same upstream read pending.
            await asyncio.wait((pending,), timeout=interval)
            if not pending.done():
                yield SSE_HEARTBEAT
                continue
            chunk = pending.result()
            pending = None
            yield chunk
    except StopAsyncIteration:
        return
    finally:
        with CancelScope(shield=True):
            if pending is not None:
                pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)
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
