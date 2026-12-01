# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exercise idle public SSE across real Gateway and Management HTTP listeners."""

import asyncio
import socket
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
import uvicorn
from fastapi import FastAPI
from starlette.responses import StreamingResponse

from contracts.agentos import AgentResume
from contracts.authentication import NorthboundContext
from gateway.application import create_gateway_app
from management.api import northbound as northbound_api
from management.services import northbound
from management.services.agent.agentos_events import present_public_resume


CASE_ID = "NB-CHAT-HEARTBEAT-D3-001"
pytestmark = [pytest.mark.case_id(CASE_ID), pytest.mark.stage("D3"), pytest.mark.asyncio]

RUN_ID = "a" * 32
CONVERSATION_ID = 42
CURSOR = f"{RUN_ID}:2"
DATA = b'data: {"type":"step","content":"continued"}'
CURSORED_EVENT = f"id: {RUN_ID}:3\n".encode() + DATA
SOURCE_EVENT = f"id: {RUN_ID}:3\nevent: agentos_observer\n".encode() + DATA + b"\n\n"


@asynccontextmanager
async def serve(app):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, lifespan="on", log_level="error", timeout_graceful_shutdown=2))
        task = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            async with asyncio.timeout(10):
                while not server.started:
                    assert not task.done(), "Case-owned HTTP server stopped during startup"
                    await asyncio.sleep(0.01)
            yield f"http://127.0.0.1:{port}"
        finally:
            server.should_exit = True
            await asyncio.wait_for(task, 10)


@pytest.fixture
def event_source(monkeypatch):
    entered = asyncio.Event()
    release = asyncio.Event()
    closed = asyncio.Event()

    async def source():
        entered.set()
        try:
            await release.wait()
            yield SOURCE_EVENT
        finally:
            closed.set()

    def project(cursor, user_id):
        upstream = StreamingResponse(source(), media_type="text/event-stream")
        return present_public_resume(upstream, cursor, user_id)

    async def start(request, user_id, tenant_id, *, final_answer_mode):
        assert (request.conversation_id, request.stream_cursor) == (CONVERSATION_ID, True)
        assert (user_id, tenant_id, final_answer_mode) == ("user", "tenant", "complete")
        return project(AgentResume(conversation_id=CONVERSATION_ID, run_id=RUN_ID), user_id)

    async def replay(cursor, user_id, tenant_id):
        assert (cursor.conversation_id, cursor.run_id, cursor.after_event_id) == (CONVERSATION_ID, RUN_ID, CURSOR)
        assert (user_id, tenant_id) == ("user", "tenant")
        return project(cursor, user_id)

    start_run = AsyncMock(side_effect=start)
    replay_run = AsyncMock(side_effect=replay)
    stop_run = AsyncMock()
    create_conversation = Mock(return_value={"conversation_id": CONVERSATION_ID})
    monkeypatch.setattr(northbound_api, "_get_northbound_context", AsyncMock(return_value=NorthboundContext(
        request_id="request", tenant_id="tenant", user_id="user", authorization="synthetic-token",
    )))
    monkeypatch.setattr(northbound, "_SSE_HEARTBEAT_INTERVAL_SECONDS", 0.05)
    monkeypatch.setattr(northbound, "check_and_consume_rate_limit", AsyncMock())
    monkeypatch.setattr(northbound, "get_agent_by_name_impl", lambda **_: {"agent_id": 7, "latest_version_no": 2})
    monkeypatch.setattr(northbound, "create_new_conversation", create_conversation)
    monkeypatch.setattr(northbound, "get_conversation_service", lambda *_: {"conversation_id": CONVERSATION_ID})
    monkeypatch.setattr(northbound, "get_conversation_history_internal", AsyncMock(return_value={}))
    monkeypatch.setattr(northbound, "idempotency_start", AsyncMock())
    monkeypatch.setattr(northbound, "_release_idempotency_after_delay", AsyncMock())
    monkeypatch.setattr(northbound, "forward_northbound_run", start_run)
    monkeypatch.setattr(northbound, "forward_conversation_resume", replay_run)
    monkeypatch.setattr(northbound, "forward_agent_stop", stop_run)
    return SimpleNamespace(
        entered=entered, release=release, closed=closed, start=start_run, replay=replay_run,
        stop=stop_run, create=create_conversation,
    )


async def frames(response):
    lines = []
    async for line in response.aiter_lines():
        if line:
            lines.append(line)
        elif lines:
            yield "\n".join(lines).encode()
            lines.clear()
    assert not lines, "Incomplete SSE frame"


@asynccontextmanager
async def chat_stream(mode):
    management = FastAPI()
    management.include_router(northbound_api.router)
    async with serve(management) as management_url:
        gateway = create_gateway_app(authentication=False, upstreams={"management": management_url})
        async with serve(gateway) as gateway_url:
            payload = {"agent_name": "agent", "query": "wait for the tool", "stream_cursor": True}
            if mode != "new":
                payload["conversation_id"] = CONVERSATION_ID
            if mode == "replay":
                payload["replay_cursor"] = CURSOR
            timeout = httpx.Timeout(5, read=1)
            async with httpx.AsyncClient(trust_env=False, timeout=timeout) as client:
                async with client.stream("POST", f"{gateway_url}/nb/v1/chat/run", json=payload) as response:
                    assert response.status_code == 200
                    assert response.headers["content-type"].startswith("text/event-stream")
                    assert response.headers["x-accel-buffering"] == "no"
                    assert response.headers["conversation_id"] == str(CONVERSATION_ID)
                    assert response.headers["x-request-id"] == "request"
                    yield response


async def assert_first_heartbeat(events, mode, event_source):
    if mode == "new":
        assert await anext(events) == b'data: {"type": "conversation_created", "content": {"conversation_id": 42}}'
    assert await anext(events) == b": keep-alive"
    assert event_source.entered.is_set()
    assert not event_source.release.is_set()


def assert_single_subscription(event_source, mode):
    if mode == "replay":
        event_source.replay.assert_awaited_once()
        event_source.start.assert_not_awaited()
    else:
        event_source.start.assert_awaited_once()
        event_source.replay.assert_not_awaited()
    if mode == "new":
        event_source.create.assert_called_once()
    else:
        event_source.create.assert_not_called()
    event_source.stop.assert_not_awaited()


@pytest.mark.parametrize("mode", ["new", "existing", "replay"])
async def test_gateway_delivers_heartbeats_during_silence_and_preserves_cursor(event_source, mode):
    async with chat_stream(mode) as response:
        events = frames(response)
        await assert_first_heartbeat(events, mode, event_source)
        assert await anext(events) == b": keep-alive"
        assert not event_source.release.is_set()
        event_source.release.set()
        assert [event async for event in events] == [CURSORED_EVENT]
        assert event_source.closed.is_set()
    assert_single_subscription(event_source, mode)


@pytest.mark.parametrize("mode", ["new", "existing", "replay"])
async def test_gateway_disconnect_releases_the_silent_reader(event_source, mode):
    async with chat_stream(mode) as response:
        await assert_first_heartbeat(frames(response), mode, event_source)
        await response.aclose()
        # Require release while both listeners are still up.
        await asyncio.wait_for(event_source.closed.wait(), 2)
        assert not event_source.release.is_set()
    assert_single_subscription(event_source, mode)
