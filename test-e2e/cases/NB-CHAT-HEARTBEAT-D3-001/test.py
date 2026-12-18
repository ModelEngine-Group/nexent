# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exercise idle public SSE across real Gateway and Runtime HTTP listeners."""

import asyncio
import socket
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
import uvicorn
from fastapi import FastAPI
from starlette.responses import StreamingResponse

from agentos.protocol import AgentResume, AgentRunReference, PreparedAgentRun, PreparedConversationIngress
from contracts.constants import environment
from agentos.northbound.chat import NorthboundPreparedChat
from gateway.application import create_gateway_app
from gateway.utils.configuration import GatewaySettings
from permission.identity.middleware import GatewayIdentityMiddleware
from agent_execution.output.northbound import finish_chat_response, with_sse_heartbeat
from infrastructure.agentos_identity import ServicePrincipal
from runtime.agentos.conversation import ingress as conversation_ingress
from runtime.agentos.northbound import ingress as northbound_ingress
from runtime.api.northbound.chat import router as northbound_chat_router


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

    reference = AgentRunReference(conversation_id=CONVERSATION_ID, run_id=RUN_ID)
    actor = ServicePrincipal("user", "tenant")
    snapshot = PreparedAgentRun.model_validate({
        **reference.model_dump(), "language": "en", "mode": "nexent", "input": {"query": "wait for the tool"},
        "resource": {"agent_id": 7, "version_no": 2, "name": "agent", "description": "test",
                     "prompt_templates": {"system_prompt": "Answer"}},
        "models": {"llm": {"model_id": 11, "alias": "demo", "revision": "revision"}},
    })

    async def prepare(payload, principal):
        assert principal == actor
        assert payload.chat.stream_cursor is True
        return NorthboundPreparedChat(conversation=PreparedConversationIngress(
            snapshot=snapshot, created=payload.chat.conversation_id is None, opening_events=[],
        ), reservation_key="fixture-reservation")

    async def replay(cursor, principal):
        assert (cursor.conversation_id, cursor.run_id, principal) == (CONVERSATION_ID, RUN_ID, actor)
        return StreamingResponse(source(), media_type="text/event-stream")

    async def heartbeat(events):
        async for item in with_sse_heartbeat(events, interval=0.05):
            yield item

    prepare_chat = AsyncMock(side_effect=prepare)
    rate_limit = AsyncMock()
    start_run = AsyncMock(return_value=reference)
    replay_run = AsyncMock(side_effect=replay)
    stop_run = AsyncMock()
    monkeypatch.setattr(environment, "JWT_SECRET", "northbound-heartbeat-d3")
    monkeypatch.setattr(environment, "GATEWAY_SIGNING_SECRET", "")
    monkeypatch.setattr(northbound_ingress, "prepare_northbound_chat", prepare_chat)
    monkeypatch.setattr(northbound_ingress, "check_and_consume_rate_limit", rate_limit)
    monkeypatch.setattr(northbound_ingress, "_record", AsyncMock())
    monkeypatch.setattr(conversation_ingress, "confirm_conversation", AsyncMock(
        return_value=SimpleNamespace(reference=reference, source_user_message_id=None),
    ))
    monkeypatch.setattr(northbound_ingress, "stop_run", stop_run)
    monkeypatch.setattr(northbound_ingress, "finish_chat_response", lambda response, request_id, conversation_id:
                        finish_chat_response(response, request_id, conversation_id, heartbeat=heartbeat))
    monkeypatch.setattr(conversation_ingress, "start_prepared_run", start_run)
    monkeypatch.setattr(conversation_ingress, "resume_run", replay_run)
    monkeypatch.setattr(conversation_ingress, "NEXENT_AGENT_CORE", "smolagents")
    return SimpleNamespace(
        entered=entered, release=release, closed=closed, start=start_run, replay=replay_run, stop=stop_run,
        prepare=prepare_chat, rate_limit=rate_limit,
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
async def chat_stream(mode, prefix):
    runtime = FastAPI(root_path="/api")
    runtime.include_router(northbound_chat_router)
    runtime.add_middleware(GatewayIdentityMiddleware, audience="runtime", required=True)

    async def identity(query):
        assert query["kind"] == "api_key" and query["access_key"] == "fixture-key"
        return {"kind": "api_key", "user_id": "user", "tenant_id": "tenant", "token_id": 19}

    async with serve(runtime) as runtime_url:
        gateway = create_gateway_app(
            settings=GatewaySettings(jwt_secret="northbound-heartbeat-d3"), authentication=True,
            identity_lookup=identity, upstreams={"runtime": runtime_url},
        )
        async with serve(gateway) as gateway_url:
            payload = {"agent_name": "agent", "query": "wait for the tool", "stream_cursor": True}
            if mode != "new":
                payload["conversation_id"] = CONVERSATION_ID
            if mode == "replay":
                payload["replay_cursor"] = CURSOR
            timeout = httpx.Timeout(5, read=1)
            async with httpx.AsyncClient(trust_env=False, timeout=timeout) as client:
                async with client.stream(
                    "POST", f"{gateway_url}{prefix}/nb/v1/chat/run", json=payload,
                    headers={"Authorization": "Bearer fixture-key", "X-Request-Id": "request"},
                ) as response:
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
    event_source.replay.assert_awaited_once()
    cursor, actor = event_source.replay.await_args.args
    assert (cursor.conversation_id, cursor.run_id, actor) == (CONVERSATION_ID, RUN_ID, ServicePrincipal("user", "tenant"))
    if mode == "replay":
        assert cursor.after_event_id == CURSOR
        event_source.rate_limit.assert_awaited_once_with("tenant")
        event_source.prepare.assert_not_awaited()
        event_source.start.assert_not_awaited()
    else:
        assert cursor.after_event_id is None
        event_source.start.assert_awaited_once()
        event_source.prepare.assert_awaited_once()
        request = event_source.prepare.await_args.args[0].chat
        assert request.conversation_id == (None if mode == "new" else CONVERSATION_ID)
    event_source.stop.assert_not_awaited()

@pytest.mark.parametrize("mode", ["new", "existing", "replay"])
@pytest.mark.parametrize("prefix", ["", "/api"])
async def test_gateway_delivers_heartbeats_during_silence_and_preserves_cursor(event_source, mode, prefix):
    async with chat_stream(mode, prefix) as response:
        events = frames(response)
        await assert_first_heartbeat(events, mode, event_source)
        assert await anext(events) == b": keep-alive"
        assert not event_source.release.is_set()
        event_source.release.set()
        assert [event async for event in events] == [CURSORED_EVENT]
        assert event_source.closed.is_set()
    assert_single_subscription(event_source, mode)


@pytest.mark.parametrize("mode", ["new", "existing", "replay"])
@pytest.mark.parametrize("prefix", ["", "/api"])
async def test_gateway_disconnect_releases_the_silent_reader(event_source, mode, prefix):
    async with chat_stream(mode, prefix) as response:
        await assert_first_heartbeat(frames(response), mode, event_source)
        await response.aclose()
        # Require release while both listeners are still up.
        await asyncio.wait_for(event_source.closed.wait(), 2)
        assert not event_source.release.is_set()
    assert_single_subscription(event_source, mode)
