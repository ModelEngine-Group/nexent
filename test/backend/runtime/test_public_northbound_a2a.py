# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from agentos.protocol import PreparedEphemeralRun, PreparedEvaluationRun
from contracts.constants import environment
from agentos.errors import RuntimeServiceUnavailableError
from agentos.northbound_a2a import NorthboundA2APrepare, NorthboundA2APrepared
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from permission.identity.downstream import IDENTITY_HEADER, sign_identity
from permission.identity.middleware import GatewayIdentityMiddleware
from runtime.agentos.a2a import ingress as a2a_ingress, preparation as a2a_preparation
from runtime.api.northbound import a2a as northbound_a2a
from starlette.responses import JSONResponse, StreamingResponse

from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.rdb.a2a_task_records import (
    A2ATaskTerminalError,
    A2ATaskUnavailableError,
)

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

    upstream_events = [
        {"type": "agent_new_run", "content": "/private/workdir"},
        {"type": "model_output_deep_thinking", "content": "internal thought"},
        {"type": "model_output_thinking", "content": "compare sales", "step_id": "step-1"},
        {"type": "tool", "tool_name": "sales", "content": "", "step_id": "step-1", "tool_call_id": "call-1"},
        {"type": "tool_result", "content": "sales retrieved", "step_id": "step-1", "tool_call_id": "call-1"},
        {"type": "model_output_thinking", "content": "summarize", "step_id": "step-2"},
        {"type": "final_answer", "content": "nested", "invocation_id": "child"},
        {"type": "final_answer", "content": "an", "answer_phase": "delta"},
        {"type": "final_answer", "content": "swer ", "answer_phase": "delta"},
        {"type": "final_answer", "content": "", "answer_phase": "complete", "accepted_answer": "answer"},
    ]
    manager.upstream_events = upstream_events

    async def events():
        for event in upstream_events:
            yield f"data: {json.dumps(event)}\n\n".encode()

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
    monkeypatch.setattr(northbound_a2a, "prepare_northbound_a2a", manager.prepare_northbound_a2a)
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
    assert all(value not in response.text for value in ("/private/workdir", "internal thought", "nested"))
    streaming = "stream" in suffix or method == "SendStreamingMessage"
    if streaming:
        frames = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
        if method:
            assert all(frame["id"] == 13 for frame in frames)
            frames = [frame["result"] for frame in frames]
        assert frames[0]["task"]["id"] == "task"
        assert frames[0]["task"]["contextId"] == "context"
        assert frames[-1]["statusUpdate"]["status"]["state"] == "TASK_STATE_COMPLETED"
        updates = [frame["artifactUpdate"] for frame in frames[1:-1]]
        assert [update["artifact"]["artifactId"] for update in updates] == ["execution-events"] * 4 + ["answer"] * 2
        assert [update["append"] for update in updates] == [False, True, True, True, False, True]
        assert all(update["taskId"] == "task" and update["contextId"] == "context" for update in updates)
        process = [update["artifact"]["parts"][0]["data"] for update in updates[:4]]
        assert process == manager.upstream_events[2:6]
        assert [update["artifact"]["parts"] for update in updates[4:]] == [[{"text": "an"}], [{"text": "swer "}]]
    else:
        data = response.json()
        if method:
            assert data["id"] == 13
            data = data["result"]
        assert data["task"]["status"]["state"] == "TASK_STATE_COMPLETED"
        assert data["task"]["artifacts"] == [{"artifactId": "answer", "parts": [{"text": "answer"}]}]
        assert "compare sales" not in response.text
    manager.prepare_northbound_a2a.assert_awaited_once_with(
        NorthboundA2APrepare(endpoint_id="agent", message=MESSAGE, token_id=9, streaming=streaming), ACTOR,
    )
    assert open_run.await_args.args[1:] == (snapshot, ACTOR)
    assert lifecycle == ["open", "close"]
    manager.project_store.assert_awaited_once_with(
        "task", "agent", "tenant", "actor", "answer", failed=False,
    )


@pytest.mark.parametrize("deltas", [[], [
    {"type": "final_answer", "answer_phase": "delta", "content": "draft"},
    {"type": "model_attempt_control", "phase": "rollback"},
]])
def test_stream_sends_accepted_only_answer_and_replaces_abandoned_draft(client, runtime, deltas):
    manager, _, _, _ = runtime
    manager.upstream_events[:] = [
        *deltas,
        {"type": "final_answer", "answer_phase": "complete", "content": "", "accepted_answer": "accepted"},
    ]
    path = "/nb/a2a/agent/message:stream"
    response = client.post(path, headers=headers(path), json=MESSAGE)
    frames = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
    updates = [frame["artifactUpdate"] for frame in frames[1:-1]]
    assert [update["append"] for update in updates] == [False] * (2 if deltas else 1)
    assert [update["artifact"]["parts"][0]["text"] for update in updates] == (
        ["draft", "accepted"] if deltas else ["accepted"]
    )
    assert {update["artifact"]["artifactId"] for update in updates} == {"answer"}
    manager.project_store.assert_awaited_once_with(
        "task", "agent", "tenant", "actor", "accepted", failed=False,
    )


def test_internal_error_becomes_failed_status_on_admitted_stream(client, runtime):
    manager, _, _, _ = runtime
    manager.upstream_events[:] = [{"type": "error", "content": "private runtime details"}]
    path = "/nb/a2a/agent/message:stream"
    response = client.post(path, headers=headers(path), json=MESSAGE)
    first, last = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
    update = last["statusUpdate"]
    assert first["task"]["id"] == update["taskId"]
    assert first["task"]["contextId"] == update["contextId"]
    assert update["status"]["state"] == "TASK_STATE_FAILED"
    assert update["status"]["message"]["parts"] == [{"text": "Agent execution failed", "mediaType": "text/plain"}]
    assert "private runtime details" not in response.text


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


def test_get_task_masks_foreign_task(client, runtime):
    manager, _, open_run, _ = runtime
    manager.get_task_store.return_value = None

    path = "/nb/a2a/agent/v1"
    response = client.post(path, headers=headers(path), json={
        "jsonrpc": "2.0", "id": 14, "method": "GetTask", "params": {"id": "foreign"},
    })

    assert response.json()["error"] == {"code": -32001, "message": "Task not found"}
    manager.prepare_northbound_a2a.assert_not_awaited()
    open_run.assert_not_awaited()


@pytest.mark.parametrize(("suffix", "method", "error", "status", "expected"), [
    ("message:send", None, HTTPException(404, detail={
        "code": "A2A_ENDPOINT_NOT_FOUND", "message": "missing endpoint",
    }), 404, "missing endpoint"),
    ("message:send", None, HTTPException(500, detail="unstructured"), 500, "Failed to send message"),
    ("message:send", None, RuntimeServiceUnavailableError("offline"), 500, "Failed to send message"),
    ("message:stream", None, RuntimeServiceUnavailableError("offline"), 200, "TASK_STATE_FAILED"),
    ("v1", "SendStreamingMessage", HTTPException(503, detail={"message": "disabled"}), 200, "disabled"),
    ("v1", "SendStreamingMessage", RuntimeServiceUnavailableError("offline"), 200, "Internal error"),
    ("v1", "SendMessage", HTTPException(409, detail={"code": "A2A_UNSUPPORTED_OPERATION"}),
     200, "Unsupported operation"),
    ("v1", "SendMessage", RuntimeServiceUnavailableError("offline"), 200, "Internal error"),
])
def test_a2a_preparation_rejection_preserves_transport_errors(client, runtime, suffix, method, error, status, expected):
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
    reply = response.json()["message"]
    assert reply["role"] == "ROLE_AGENT"
    assert reply["contextId"] == "context"
    assert reply["parts"] == [{"text": "answer", "mediaType": "text/plain"}]
    assert "compare sales" not in response.text
    assert lifecycle == ["open", "close"]
    manager.project_store.assert_awaited_once_with(
        None, "agent", "tenant", "actor", "answer", failed=False,
    )


@pytest.mark.asyncio
async def test_local_a2a_preparation_reads_publication_and_forwards_history(monkeypatch, mocker):
    async def offload(_name, function, *args, lane, owner):
        assert (lane, owner) == ("control-io", "runtime")
        return function(*args)

    monkeypatch.setattr(a2a_preparation, "run_blocking", offload)
    read = mocker.patch.object(a2a_preparation, "read_published_a2a_endpoint", return_value={
        "agent_id": 7, "version": "3", "is_enabled": True,
    })
    store = mocker.patch.object(a2a_preparation, "record_inbound_message", return_value=("task", "ctx", True))
    compiled = PreparedEvaluationRun.model_validate({
        "mode": "nexent",
        "resource": {"agent_id": 7, "version_no": 3, "name": "agent", "description": "", "prompt_templates": {}},
        "models": {"llm": {"model_id": 11, "alias": "llm", "revision": "rev"}},
        "input": {"query": "hello"},
    })
    compile_run = mocker.patch.object(a2a_preparation, "compile_persisted_snapshot", return_value=compiled)
    message = {
        "message": {**MESSAGE["message"], "taskId": "task", "metadata": {"customer": "example"}},
        "history": [{"role": "ROLE_AGENT", "parts": [{"text": "previous answer"}]}],
    }

    prepared = await a2a_preparation.prepare_northbound_a2a(
        NorthboundA2APrepare(endpoint_id="agent", message=message), ACTOR,
    )

    read.assert_called_once_with("agent", ACTOR.tenant_id)
    store.assert_called_once_with("agent", ACTOR.tenant_id, ACTOR.user_id, message, force_task=False)
    agent_id, version, query, actor = compile_run.call_args.args
    assert (agent_id, version, actor) == (7, 3, ACTOR)
    assert query.startswith("hello")
    assert [(item.role, item.content) for item in compile_run.call_args.kwargs["history"]] == [
        ("assistant", "previous answer"),
    ]
    assert prepared.snapshot.runtime_metadata == {"customer": "example"}
    assert (prepared.task_id, prepared.context_id, prepared.is_complex) == ("task", "ctx", True)


@pytest.mark.parametrize(("endpoint", "task_error", "status", "code"), [
    (None, None, 404, "A2A_ENDPOINT_NOT_FOUND"),
    ({"version": "3", "is_enabled": False}, None, 503, "A2A_ENDPOINT_DISABLED"),
    ({"version": "0", "is_enabled": True}, None, 404, "A2A_ENDPOINT_NOT_FOUND"),
    ({"version": "3", "is_enabled": True}, A2ATaskUnavailableError, 404, "A2A_TASK_NOT_FOUND"),
    ({"version": "3", "is_enabled": True}, A2ATaskTerminalError, 409, "A2A_UNSUPPORTED_OPERATION"),
])
def test_local_preparation_rejects_unavailable_endpoint_or_task(mocker, endpoint, task_error, status, code):
    mocker.patch.object(a2a_preparation, "read_published_a2a_endpoint", return_value=endpoint)
    store = mocker.patch.object(a2a_preparation, "record_inbound_message", side_effect=task_error)
    compile_run = mocker.patch.object(a2a_preparation, "compile_persisted_snapshot")
    with pytest.raises(HTTPException) as error:
        a2a_preparation._prepare_northbound_a2a(NorthboundA2APrepare(endpoint_id="agent", message=MESSAGE), ACTOR)
    assert (error.value.status_code, error.value.detail["code"]) == (status, code)
    assert store.call_count == int(task_error is not None)
    compile_run.assert_not_called()


def test_local_compiler_failure_keeps_task_for_terminal_projection(mocker):
    mocker.patch.object(a2a_preparation, "read_published_a2a_endpoint", return_value={
        "agent_id": 7, "version": "3", "is_enabled": True,
    })
    mocker.patch.object(a2a_preparation, "record_inbound_message", return_value=("task", "ctx", True))
    mocker.patch.object(a2a_preparation, "compile_persisted_snapshot", side_effect=ValueError("internal diagnostic"))
    prepared = a2a_preparation._prepare_northbound_a2a(
        NorthboundA2APrepare(endpoint_id="agent", message=MESSAGE), ACTOR,
    )
    assert prepared.snapshot is None
    assert prepared.error == "Agent resources could not be prepared for AgentOS"
    assert (prepared.task_id, prepared.context_id, prepared.is_complex) == ("task", "ctx", True)
