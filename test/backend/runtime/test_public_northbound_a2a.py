# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.responses import JSONResponse, StreamingResponse

from contracts.agentos import PreparedEphemeralRun
from contracts.constants import environment
from contracts.errors.exceptions import RuntimeServiceUnavailableError, RuntimeUpstreamError
from contracts.northbound_a2a import NorthboundA2APrepare, NorthboundA2APrepared
from gateway.identity.downstream import IDENTITY_HEADER, sign_identity
from gateway.identity.middleware import GatewayIdentityMiddleware
from infrastructure.agentos_identity import ServicePrincipal
from runtime.agentos import a2a_ingress
from runtime.api import northbound_a2a

ACTOR = ServicePrincipal("actor", "tenant")
RUN_ID = "a" * 32
MESSAGE = {"message": {"messageId": "input", "role": "ROLE_USER", "parts": [{"text": "hello"}]}}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(environment, "JWT_SECRET", "northbound-a2a-test")
    app = FastAPI(root_path="/api")
    app.include_router(northbound_a2a.router)
    app.add_middleware(GatewayIdentityMiddleware, audience="runtime", required=True)
    return TestClient(app)


@pytest.fixture
def runtime(monkeypatch):
    snapshot = PreparedEphemeralRun.model_validate({
        "run_id": RUN_ID, "mode": "nexent",
        "resource": {"agent_id": 7, "version_no": 3, "name": "agent", "description": "", "prompt_templates": {}},
        "models": {"llm": {"model_id": 11, "alias": "llm", "revision": "rev"}},
        "input": {"query": "hello"},
    })
    manager = SimpleNamespace(
        prepare_northbound_a2a=AsyncMock(return_value=NorthboundA2APrepared(
            snapshot=snapshot, task_id="task", context_id="context", is_complex=True,
        )),
        get_task_store=AsyncMock(return_value={"id": "task"}),
        project_store=AsyncMock(return_value=True),
    )
    lifecycle = []

    async def events():
        yield b'data: {"type":"final_answer","content":"answer"}\n\n'

    @asynccontextmanager
    async def consume():
        lifecycle.append("open")
        try:
            yield
        finally:
            lifecycle.append("close")

    response = StreamingResponse(events(), media_type="text/event-stream")
    response.consume = consume
    open_run = AsyncMock(return_value=response)
    async def storage(_name, function, *args, lane, owner, **kwargs):
        assert (lane, owner) == ("control-io", "runtime")
        operation = manager.get_task_store if function is a2a_ingress.load_task_view else manager.project_store
        return await operation(*args, **kwargs)

    monkeypatch.setattr(a2a_ingress, "run_blocking", storage)
    monkeypatch.setattr(northbound_a2a, "_management_client", lambda: manager)
    monkeypatch.setattr(a2a_ingress, "open_ephemeral_run", open_run)
    return manager, snapshot, open_run, lifecycle


def headers(path, audience="runtime"):
    actor = {"kind": "api_key", "user_id": ACTOR.user_id, "tenant_id": ACTOR.tenant_id, "token_id": 9}
    return {IDENTITY_HEADER: sign_identity(actor, audience, "POST", path, b"")}


@pytest.mark.parametrize("prefix", ["/nb/a2a/agent", "/api/nb/a2a/agent"])
@pytest.mark.parametrize("suffix,method", [
    ("message:send", None), ("message:stream", None), ("v1", "SendMessage"), ("v1", "SendStreamingMessage"),
])
def test_a2a_execution_uses_runtime_and_projects_the_result(client, runtime, prefix, suffix, method):
    manager, snapshot, open_run, lifecycle = runtime
    path = f"{prefix}/{suffix}"
    payload = {"jsonrpc": "2.0", "id": 13, "method": method, "params": MESSAGE} if method else MESSAGE
    assert client.post(path, headers=headers(path, "management"), json=payload).status_code == 401
    response = client.post(path, headers=headers(path), json=payload)

    assert response.status_code == 200
    assert response.headers["X-AgentOS-Run-ID"] == RUN_ID
    if "stream" in suffix or method == "SendStreamingMessage":
        frames = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
        if method:
            assert all(frame["id"] == 13 for frame in frames)
            frames = [frame["result"] for frame in frames]
        assert frames[-1]["statusUpdate"]["status"]["state"] == "TASK_STATE_COMPLETED"
        assert "answer" in response.text
    else:
        data = response.json()
        if method:
            assert data["id"] == 13
            data = data["result"]
        assert data["task"]["status"]["state"] == "TASK_STATE_COMPLETED"
        assert "answer" in response.text
    manager.prepare_northbound_a2a.assert_awaited_once_with(
        NorthboundA2APrepare(endpoint_id="agent", message=MESSAGE, token_id=9), "actor", "tenant",
    )
    assert open_run.await_args.args[1:] == (snapshot, ACTOR)
    assert lifecycle == ["open", "close"]
    manager.project_store.assert_awaited_once_with(
        "task", "agent", "tenant", "actor", "answer", failed=False,
    )


def test_jsonrpc_get_task_uses_signed_lookup_without_opening_worker(client, runtime):
    manager, _, open_run, _ = runtime
    path = "/nb/a2a/agent/v1"
    response = client.post(path, headers=headers(path), json={
        "jsonrpc": "2.0", "id": 13, "method": "GetTask", "params": {"id": "task"},
    })
    assert response.json() == {"jsonrpc": "2.0", "id": 13, "result": {"id": "task"}}
    manager.get_task_store.assert_awaited_once_with(
        "task", "agent", "tenant", "actor",
    )
    manager.prepare_northbound_a2a.assert_not_awaited()
    open_run.assert_not_awaited()


def test_get_task_does_not_require_management_and_masks_foreign_task(client, runtime, monkeypatch):
    manager, _, open_run, _ = runtime
    manager.get_task_store.return_value = None

    def unexpected_client():
        pytest.fail("GetTask attempted to construct a Management client")

    monkeypatch.setattr(northbound_a2a, "_management_client", unexpected_client)
    path = "/nb/a2a/agent/v1"
    response = client.post(path, headers=headers(path), json={
        "jsonrpc": "2.0", "id": 14, "method": "GetTask", "params": {"id": "foreign"},
    })

    assert response.json()["error"] == {"code": -32001, "message": "Task not found"}
    open_run.assert_not_awaited()


@pytest.mark.parametrize(("suffix", "method", "error", "status", "expected"), [
    ("message:send", None, RuntimeUpstreamError(404, b'{"detail":{"code":"A2A_ENDPOINT_NOT_FOUND","message":"missing endpoint"}}', {}),
     404, "missing endpoint"),
    ("message:send", None, RuntimeUpstreamError(500, b"unstructured", {}), 500, "Failed to send message"),
    ("message:send", None, RuntimeServiceUnavailableError("offline"), 500, "Failed to send message"),
    ("message:stream", None, RuntimeServiceUnavailableError("offline"), 200, "TASK_STATE_FAILED"),
    ("v1", "SendStreamingMessage", RuntimeUpstreamError(503, b'{"detail":{"message":"disabled"}}', {}), 200, "disabled"),
    ("v1", "SendStreamingMessage", RuntimeServiceUnavailableError("offline"), 200, "Internal error"),
    ("v1", "SendMessage", RuntimeUpstreamError(409, b'{"detail":{"code":"A2A_UNSUPPORTED_OPERATION"}}', {}),
     200, "Unsupported operation"),
    ("v1", "SendMessage", RuntimeServiceUnavailableError("offline"), 200, "Internal error"),
])
def test_a2a_management_rejection_preserves_transport_errors(client, runtime, suffix, method, error, status, expected):
    manager, _, open_run, _ = runtime
    manager.prepare_northbound_a2a.side_effect = error
    path = f"/nb/a2a/agent/{suffix}"
    payload = {"jsonrpc": "2.0", "id": 13, "method": method, "params": MESSAGE} if method else MESSAGE

    response = client.post(path, headers=headers(path), json=payload)

    assert response.status_code == status
    assert expected in response.text
    if suffix == "message:stream" or method == "SendStreamingMessage":
        assert response.headers["content-type"].startswith("text/event-stream")
    manager.project_store.assert_not_awaited()
    open_run.assert_not_awaited()


@pytest.mark.parametrize(("method", "code"), [("GetTask", -32603), ("CancelTask", -32601)])
def test_rpc_rejects_missing_task_id_or_unsupported_method_without_worker(client, runtime, method, code):
    manager, _, open_run, _ = runtime
    path = "/nb/a2a/agent/v1"
    response = client.post(path, headers=headers(path), json={
        "jsonrpc": "2.0", "id": 13, "method": method, "params": {},
    })

    assert response.status_code == 200
    assert response.json()["error"]["code"] == code
    manager.get_task_store.assert_not_awaited()
    manager.prepare_northbound_a2a.assert_not_awaited()
    open_run.assert_not_awaited()


@pytest.mark.parametrize(("suffix", "failure", "safe_message"), [
    ("message:send", "missing", "Agent resources could not be prepared for AgentOS"),
    ("message:stream", "rejected", "Worker is busy"),
    ("message:stream", "unexpected", "Agent execution failed"),
])
def test_runtime_failure_is_projected_without_exposing_internal_details(client, runtime, suffix, failure, safe_message):
    manager, _, open_run, lifecycle = runtime
    if failure == "missing":
        manager.prepare_northbound_a2a.return_value.snapshot = None
    if failure == "rejected":
        open_run.return_value = JSONResponse({"message": "Worker is busy"}, status_code=429)
    if failure == "unexpected":
        open_run.side_effect = RuntimeError("private failure")
        manager.project_store.side_effect = RuntimeError("database disconnected")
    path = f"/nb/a2a/agent/{suffix}"

    response = client.post(path, headers=headers(path), json=MESSAGE)

    assert response.status_code == 200
    assert safe_message in response.text
    assert "private failure" not in response.text
    if suffix == "message:stream":
        assert "TASK_STATE_FAILED" in response.text
        assert "TASK_STATE_COMPLETED" not in response.text
    manager.project_store.assert_awaited_once_with(
        "task", "agent", "tenant", "actor", safe_message, failed=True,
    )
    assert open_run.await_count == int(failure != "missing")
    assert lifecycle == []


def test_simple_a2a_request_returns_agent_message_without_task(client, runtime):
    manager, _, _, lifecycle = runtime
    manager.prepare_northbound_a2a.return_value = manager.prepare_northbound_a2a.return_value.model_copy(
        update={"task_id": None, "is_complex": False},
    )
    path = "/nb/a2a/agent/message:send"
    response = client.post(path, headers=headers(path), json=MESSAGE)

    assert response.status_code == 200
    assert response.json()["message"]["role"] == "ROLE_AGENT"
    assert "answer" in response.text
    assert lifecycle == ["open", "close"]
    manager.project_store.assert_awaited_once_with(
        None, "agent", "tenant", "actor", "answer", failed=False,
    )
