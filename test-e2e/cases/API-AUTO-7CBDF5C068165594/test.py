# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""HTTP overload responses at the conversation and Northbound facades."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi import FastAPI
from redis.exceptions import ConnectionError as RedisConnectionError

from agentos.protocol import AgentOperation
from contracts.access.authentication import NorthboundContext
from contracts.constants import environment
from contracts.errors.exceptions import RuntimeQueueTimeoutError
from agentos.errors import RuntimeUpstreamError
from agentos.identity import ServicePrincipal
from permission.identity.agentos import sign_call
from management.api.northbound import routes as northbound
from management.api.agent import conversation_run
from nexent.core.concurrency.errors import ThreadCapacityExceeded, ThreadQueueTimedOut
from runtime.agentos.lifecycle import commands as resume
from runtime.agentos.middleware import AgentOSMiddleware
from runtime.api.agent import conversation as runtime_conversation_run
from runtime.api.northbound import chat as runtime_northbound_chat


@pytest.mark.stage("D2")
@pytest.mark.case_id("API-AUTO-7CBDF5C068165594")
@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/agent/run", "/nb/v1/chat/run"])
@pytest.mark.parametrize(
    ("code", "message", "retry_after"),
    [
        ("THREAD_POOL_CAPACITY_FULL", "The thread pool is at capacity.", "1"),
        (
            "THREAD_POOL_QUEUE_TIMEOUT",
            "Thread pool queue wait timed out.",
            str(RuntimeQueueTimeoutError(30).retry_after_seconds),
        ),
    ],
)
async def test_runtime_overload_error_contract(monkeypatch, path, code, message, retry_after):
    app = FastAPI()
    app.include_router(conversation_run.router)
    app.include_router(northbound.router)
    body = {"code": code, "message": message, "retryable": True}
    runtime = AsyncMock(
        side_effect=RuntimeUpstreamError(
            429, json.dumps(body).encode(), {"Content-Type": "application/json", "Retry-After": retry_after},
        ),
    )
    if path == "/agent/run":
        monkeypatch.setattr(conversation_run, "get_current_user_id", lambda _: ("test-user", "test-tenant"))
        monkeypatch.setattr(conversation_run, "forward_conversation_run", runtime)
        request = {"agent_id": 1, "query": "hello"}
    else:
        actor = NorthboundContext("test-request", "test-tenant", "test-user", "")
        monkeypatch.setattr(northbound, "_get_northbound_context", AsyncMock(return_value=actor))
        monkeypatch.setattr(northbound, "start_streaming_chat", runtime)
        request = {"agent_name": "test-agent", "query": "hello"}

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://testserver") as client:
        response = await client.post(path, json=request)

    runtime.assert_awaited_once()
    assert response.status_code == 429, response.text
    assert response.headers["content-type"].startswith("application/json")
    assert response.headers["Retry-After"] == retry_after
    assert response.json() == body


@pytest.mark.stage("D2")
@pytest.mark.case_id("API-AUTO-7CBDF5C068165594")
@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/agent/run", "/nb/v1/chat/run"])
@pytest.mark.parametrize("error,code,message,retry_after", [
    (ThreadCapacityExceeded("control-io", 48, 32), "THREAD_POOL_CAPACITY_FULL", "The thread pool is at capacity.", "1"),
    (ThreadQueueTimedOut("control-io", 3), "THREAD_POOL_QUEUE_TIMEOUT", "Thread pool queue wait timed out.", "3"),
])
async def test_direct_runtime_rejects_thread_pool_overload(monkeypatch, path, error, code, message, retry_after):
    app = FastAPI()
    app.include_router(runtime_conversation_run.router)
    app.include_router(runtime_northbound_chat.router)
    reject = AsyncMock(side_effect=error)
    if path == "/agent/run":
        monkeypatch.setattr(runtime_conversation_run, "trusted_identity", lambda: {
            "kind": "session", "user_id": "test-user", "tenant_id": "test-tenant",
        })
        monkeypatch.setattr(runtime_conversation_run, "open_conversation", reject)
        body = {"agent_id": 1, "query": "hello"}
    else:
        monkeypatch.setattr(runtime_northbound_chat, "trusted_identity", lambda: {
            "kind": "api_key", "user_id": "test-user", "tenant_id": "test-tenant", "token_id": 1,
        })
        monkeypatch.setattr(runtime_northbound_chat, "run_northbound_chat", reject)
        body = {"agent_name": "test-agent", "query": "hello"}

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://testserver") as client:
        response = await client.post(path, json=body)

    reject.assert_awaited_once()
    assert response.status_code == 429, response.text
    assert response.headers["retry-after"] == retry_after
    assert response.json() == {
        "code": code, "message": message, "retryable": True,
    }


@pytest.mark.stage("D2")
@pytest.mark.case_id("API-AUTO-7CBDF5C068165594")
@pytest.mark.asyncio
@pytest.mark.parametrize("operation,task", [
    (AgentOperation.RESUME, "agentos-resume-replay"), (AgentOperation.INSPECT, "agentos-read-execution"),
])
@pytest.mark.parametrize("error,code,message,retry_after", [
    (ThreadCapacityExceeded("control-io", 48, 32), "THREAD_POOL_CAPACITY_FULL", "The thread pool is at capacity.", "1"),
    (ThreadQueueTimedOut("control-io", 3), "THREAD_POOL_QUEUE_TIMEOUT", "Thread pool queue wait timed out.", "3"),
])
async def test_signed_runtime_lifecycle_preserves_thread_rejection(monkeypatch, operation, task, error, code, message, retry_after):
    async def runtime_io(name, *_args, **_kwargs):
        if name == "agentos-run-ownership":
            return True
        assert name == task
        raise error

    monkeypatch.setattr(environment, "JWT_SECRET", "synthetic-overload-fixture")
    monkeypatch.setattr(resume, "_control_io", runtime_io)
    monkeypatch.setattr(resume, "runtime_state_service", SimpleNamespace(enabled=True))
    actor = ServicePrincipal("test-user", "test-tenant")
    run_id = "a" * 32
    body = json.dumps({"run_id": run_id, "conversation_id": 42}).encode()
    app = FastAPI()
    app.add_middleware(AgentOSMiddleware)
    app.include_router(resume.create_run_lifecycle_router())

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://testserver") as client:
        response = await client.post(
            operation.value, content=body, headers={"Authorization": f"Bearer {sign_call(operation, body, actor)}"},
        )

    assert response.status_code == 429, response.text
    assert response.headers["retry-after"] == retry_after
    assert response.headers["x-agentos-run-id"] == run_id
    assert response.json() == {
        "code": code, "message": message, "retryable": True,
    }


@pytest.mark.stage("D2")
@pytest.mark.case_id("API-AUTO-7CBDF5C068165594")
@pytest.mark.asyncio
async def test_signed_runtime_follow_reports_async_redis_connection_error(monkeypatch):
    start = ("0-1", {"kind": "start"})
    replay = Mock(return_value=([start], [], [start]))
    wait = AsyncMock(side_effect=RedisConnectionError("Too many connections"))

    async def runtime_io(name, fn, *args, **_kwargs):
        if name == "agentos-run-ownership":
            return True
        assert name == "agentos-resume-replay"
        return fn(*args)

    monkeypatch.setattr(environment, "JWT_SECRET", "synthetic-overload-fixture")
    monkeypatch.setattr(resume, "_control_io", runtime_io)
    monkeypatch.setattr(resume, "runtime_state_service", SimpleNamespace(enabled=True))
    monkeypatch.setattr(resume, "RunJournal", lambda *_args: SimpleNamespace(replay=replay, wait=wait))
    actor = ServicePrincipal("test-user", "test-tenant")
    operation = AgentOperation.RESUME
    body = json.dumps({"run_id": "a" * 32, "conversation_id": 42}).encode()
    app = FastAPI()
    app.add_middleware(AgentOSMiddleware)
    app.include_router(resume.create_run_lifecycle_router())

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://testserver") as client:
        response = await client.post(operation.value, content=body, headers={
            "Authorization": f"Bearer {sign_call(operation, body, actor)}",
        })

    assert response.status_code == 200
    assert response.text.startswith("event: agentos_error\ndata: ")
    error = json.loads(response.text.split("\ndata: ", 1)[1])
    assert error["code"] == "AGENTOS_REDIS_ASYNC_CONNECTION_UNAVAILABLE"
    assert error["retryable"] is True
    assert "asynchronous Redis connection" in error["message"]
    replay.assert_called_once_with("0-1")
    wait.assert_awaited_once_with("0-1")
