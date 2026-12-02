# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.responses import StreamingResponse

from contracts.agentos import PreparedEphemeralRun
from contracts.constants import environment
from contracts.northbound_a2a import NorthboundA2APrepare, NorthboundA2APrepared, NorthboundA2AResult, NorthboundA2ATask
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
        get_northbound_a2a_task=AsyncMock(return_value={"id": "task"}),
        project_northbound_a2a=AsyncMock(),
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
    manager.project_northbound_a2a.assert_awaited_once_with(
        NorthboundA2AResult(endpoint_id="agent", task_id="task", text="answer"), "actor", "tenant",
    )


def test_jsonrpc_get_task_uses_signed_lookup_without_opening_worker(client, runtime):
    manager, _, open_run, _ = runtime
    path = "/nb/a2a/agent/v1"
    response = client.post(path, headers=headers(path), json={
        "jsonrpc": "2.0", "id": 13, "method": "GetTask", "params": {"id": "task"},
    })
    assert response.json() == {"jsonrpc": "2.0", "id": 13, "result": {"id": "task"}}
    manager.get_northbound_a2a_task.assert_awaited_once_with(
        NorthboundA2ATask(endpoint_id="agent", task_id="task"), "actor", "tenant",
    )
    manager.prepare_northbound_a2a.assert_not_awaited()
    open_run.assert_not_awaited()
