# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Native A2A preserves the configured transport, result, and cancellation ownership."""

import asyncio
import json
import threading
from concurrent.futures import Future
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from a2a.client.errors import A2AClientTimeoutError
from a2a.types import StreamResponse
from google.protobuf.json_format import ParseDict

from nexent.core.agents.cores.jiuwen import a2a
from nexent.core.agents.resources.a2a import A2AAgentInfo
from nexent.core.concurrency import ExecutionState, LanePolicy, ManagedTaskSpec, RunCancellationScope, ThreadManager


@pytest.fixture
def invoke():
    scope = RunCancellationScope()

    async def run(info, *, timeout=2, on_preview=None):
        result = await a2a.invoke_native_a2a(
            info, "Find the document", scope=scope,
            runtime_metadata={"trace": "run-trace", "user_context": {"user": "stale"}},
            user_context={"user": "authorized"}, timeout=timeout, close_timeout=0.1, on_preview=on_preview,
        )
        return result

    return run, scope


@pytest.fixture
def transport(mocker):
    def bind(handler):
        return mocker.patch.object(
            a2a.httpx, "AsyncClient",
            side_effect=lambda **kwargs: client_type(transport=httpx.MockTransport(handler), **kwargs),
        )

    client_type = httpx.AsyncClient
    return bind


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol,endpoint", [
    ("JSONRPC", "/remote"), ("HTTP+JSON", "/remote/message:send"), ("HTTP+JSON", "/remote/message:stream"),
])
async def test_native_a2a_stream_uses_configured_endpoint_and_joins_chunks(invoke, transport, protocol, endpoint):
    run, scope = invoke

    def respond(request):
        body = json.loads(request.content)
        assert request.method == "POST"
        assert request.url.path == ("/remote" if protocol == "JSONRPC" else "/remote/message:stream")
        assert request.headers["authorization"] == "Bearer test-remote"
        assert request.headers["x-bound"] == "profile"
        assert request.headers["a2a-version"] == "1.0"
        if protocol == "JSONRPC":
            assert body["method"] == "SendStreamingMessage"
        message = body.get("params", body)["message"]
        assert message["metadata"] == {"trace": "run-trace", "user_context": {"user": "authorized"}}
        assert message["parts"] == [{"text": "Find the document"}]
        events = [
            {"artifactUpdate": {
                "taskId": "remote-task", "contextId": "remote-context",
                "artifact": {"artifactId": "text", "parts": [{"text": "first"}]},
            }},
            {"artifactUpdate": {
                "taskId": "remote-task", "contextId": "remote-context", "append": True,
                "artifact": {"artifactId": "text", "parts": [{"text": " second"}]},
            }},
            {"statusUpdate": {
                "taskId": "remote-task", "contextId": "remote-context", "status": {"state": "TASK_STATE_COMPLETED"},
            }},
        ]
        if protocol == "JSONRPC":
            events = [{"jsonrpc": "2.0", "id": body["id"], "result": event} for event in events]
        return httpx.Response(
            200, headers={"Content-Type": "text/event-stream"},
            text="".join(f"data: {json.dumps(event)}\n\n" for event in events),
        )

    factory = transport(respond)
    remote = A2AAgentInfo(
        "external", "Remote", f"https://a2a.example{endpoint}", api_key="test-remote",
        protocol_type=protocol, raw_card={"capabilities": {"streaming": True}}, custom_headers={"X-Bound": "profile"},
    )
    previews = []
    assert await run(remote, on_preview=previews.append) == "first second"
    assert previews == ["first", "first second"]
    assert factory.call_args.kwargs["verify"] is True
    assert not scope._closers


@pytest.mark.asyncio
@pytest.mark.parametrize("answer_kind,expected", [
    ("artifact", "polled result"), ("status", "task status text"), ("empty", "No response received"),
    ("message", "immediate reply"),
])
async def test_native_a2a_returns_final_snapshot_or_immediate_reply(invoke, transport, answer_kind, expected):
    run, scope = invoke
    methods = []

    def respond(request):
        body = json.loads(request.content)
        method = body["method"]
        methods.append(method)
        if method == "SendMessage":
            if answer_kind == "message":
                value = {"message": {"role": "ROLE_AGENT", "messageId": "reply", "parts": [{"text": expected}]}}
            else:
                value = {"task": {
                    "id": "owned", "contextId": "context", "status": {"state": "TASK_STATE_WORKING"},
                    "artifacts": [{"artifactId": "text", "parts": [{"text": "provisional text"}]}]
                    if answer_kind == "artifact" else [],
                }}
        else:
            assert method == "GetTask"
            assert body["params"]["id"] == "owned"
            value = {"id": "owned", "contextId": "context", "status": {"state": "TASK_STATE_COMPLETED"}}
            if answer_kind == "artifact":
                value["artifacts"] = [{"artifactId": "text", "parts": [{"text": expected}]}]
            if answer_kind == "status":
                value["status"]["message"] = {"parts": [{"text": expected}]}
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": value})

    transport(respond)
    remote = A2AAgentInfo("external", "Remote", "https://a2a.example/remote", transport_type="http")
    assert await run(remote) == expected
    assert methods == (["SendMessage"] if answer_kind == "message" else ["SendMessage", "GetTask"])
    assert not scope._closers


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["provider_timeout", "unknown_task", "remote_cancel_error", "local_cancel"])
async def test_native_a2a_cancels_only_a_known_active_task(invoke, mocker, caplog, failure):
    run, scope = invoke
    ready, closed = asyncio.Event(), asyncio.Event()

    async def events(_request):
        try:
            if failure != "unknown_task":
                yield ParseDict({"statusUpdate": {"taskId": "owned", "status": {"state": "TASK_STATE_WORKING"}}},
                                StreamResponse())
            if failure == "local_cancel":
                ready.set()
                await asyncio.Future()
            raise A2AClientTimeoutError("private provider payload")
        finally:
            closed.set()

    cancel = AsyncMock(side_effect=RuntimeError("private remote body") if failure == "remote_cancel_error" else None)
    mocker.patch.object(a2a, "_ConfiguredA2AClient", return_value=SimpleNamespace(events=events, cancel_task=cancel))
    remote = A2AAgentInfo("external", "Remote", "https://a2a.example/remote")
    task = asyncio.create_task(run(remote))
    if failure == "local_cancel":
        await asyncio.wait_for(ready.wait(), timeout=1)
        scope.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        with pytest.raises(TimeoutError, match="^A2A request timed out$"):
            await task
        assert "event=a2a_request_timeout" in caplog.text
    if failure == "unknown_task":
        cancel.assert_not_awaited()
    else:
        cancel.assert_awaited_once_with("owned")
    assert ("event=a2a_remote_cancel_failed" in caplog.text) is (failure == "remote_cancel_error")
    assert "private" not in caplog.text
    assert closed.is_set() and not scope._closers


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["unsupported", "cancelled", "expired"])
async def test_native_a2a_rejects_dispatch_without_its_transport_or_run_budget(invoke, mocker, state):
    run, scope = invoke
    remote = A2AAgentInfo("external", "Remote", "https://a2a.example/remote")
    client = mocker.patch.object(a2a, "_ConfiguredA2AClient")
    if state == "unsupported":
        remote.protocol_type = "GRPC"
        with pytest.raises(ValueError, match="Unsupported"):
            await run(remote)
        client.assert_not_called()
    elif state == "cancelled":
        scope.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run(remote)
        client.assert_not_called()
    else:
        with pytest.raises(TimeoutError, match="before dispatch"):
            await run(remote, timeout=0)
        client.return_value.events.assert_not_called()
    assert not scope._closers


@pytest.mark.asyncio
@pytest.mark.parametrize("cancelled", [False, True])
@pytest.mark.parametrize("waiting_for", ["batch", "platform"])
async def test_queued_native_a2a_does_not_dispatch_after_deadline_or_cancel(mocker, cancelled, waiting_for):
    manager = ThreadManager("a2a-test", {"model-tool-io": LanePolicy("model-tool-io", 1, 1)})
    manager.start()
    release = threading.Event()
    slots = None
    peer = None
    if waiting_for == "batch":
        slots = asyncio.Semaphore(0)
    else:
        peer = manager.submit("model-tool-io", ManagedTaskSpec("peer", "test", close_hook=release.set), release.wait)
    info = A2AAgentInfo("remote", "Peer", "https://peer.invalid/api")
    scope = RunCancellationScope()
    client = mocker.patch.object(a2a.httpx, "AsyncClient")
    queued = asyncio.create_task(a2a.invoke_native_a2a(
        info, "Inspect", scope=scope, runtime_metadata={}, user_context={}, timeout=2 if cancelled else .05,
        close_timeout=.1, batch_slots=slots, manager=manager,
    ))
    try:
        await asyncio.sleep(0)
        assert not queued.done()
        pending = [execution for execution in manager.snapshot().executions if execution.task_name == "jiuwen-a2a"]
        if peer is None:
            assert not pending
        else:
            assert [execution.state for execution in pending] == [ExecutionState.QUEUED]
        if cancelled:
            scope.cancel()
        with pytest.raises(asyncio.CancelledError if cancelled else TimeoutError):
            await asyncio.wait_for(queued, timeout=1)
        if slots is not None:
            slots.release()
            async with asyncio.timeout(1), slots:
                pass
        if peer is not None:
            assert not peer.future.done()
    finally:
        release.set()
        queued.cancel()
        await asyncio.gather(queued, return_exceptions=True)
        assert not (await manager.shutdown(timeout=3)).stuck_execution_ids
    client.assert_not_called()
    assert not scope._closers


@pytest.mark.asyncio
@pytest.mark.parametrize("manager_cancels", [False, True])
async def test_admitted_a2a_holds_and_releases_its_model_io_worker(transport, manager_cancels):
    manager = ThreadManager("a2a-test", {"model-tool-io": LanePolicy("model-tool-io", 1, 1)})
    manager.start()
    scope = RunCancellationScope()
    request_started, reply = asyncio.Event(), asyncio.Event()
    info = A2AAgentInfo("remote", "Peer", "https://peer.invalid/api", transport_type="http")

    async def respond(request):
        request_started.set()
        await reply.wait()
        request_id = json.loads(request.content)["id"]
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": request_id, "result": {"message": {
            "role": "ROLE_AGENT", "messageId": "reply", "parts": [{"text": "Inspection complete"}],
        }}})

    client = transport(respond)
    slots = asyncio.Semaphore(1)
    call = asyncio.create_task(a2a.invoke_native_a2a(
        info, "Inspect", scope=scope, runtime_metadata={}, user_context={}, timeout=3,
        close_timeout=.1, batch_slots=slots, manager=manager,
    ))
    try:
        await asyncio.wait_for(request_started.wait(), timeout=2)
        leased, = [item for item in manager.snapshot().executions if item.task_name == "jiuwen-a2a"]
        assert leased.state is ExecutionState.RUNNING
        assert slots.locked()
        if manager_cancels:
            outcome = await asyncio.to_thread(manager.cancel, leased.execution_id, reason="test stop", wait_timeout=1)
            assert not outcome.stuck
            with pytest.raises(asyncio.CancelledError):
                await call
        else:
            reply.set()
            assert await call == "Inspection complete"
        assert not slots.locked()
        client.assert_called_once()
        assert not scope._closers

        next_call = manager.submit("model-tool-io", ManagedTaskSpec("next", "test"), lambda: "worker is free")
        assert await asyncio.wait_for(asyncio.wrap_future(next_call.future), timeout=1) == "worker is free"
    finally:
        reply.set()
        call.cancel()
        await asyncio.gather(call, return_exceptions=True)
        assert not (await manager.shutdown(timeout=3)).stuck_execution_ids


@pytest.mark.asyncio
@pytest.mark.parametrize("cancelled", [False, True])
async def test_a2a_does_not_contact_provider_if_admission_future_already_finished(mocker, cancelled):
    future = Future()
    if cancelled:
        future.cancel()
    else:
        future.set_exception(RuntimeError("worker could not start"))
    manager = mocker.Mock()
    manager.submit.return_value.future = future
    scope = RunCancellationScope()
    slots = asyncio.Semaphore(1)
    client = mocker.patch.object(a2a.httpx, "AsyncClient")
    info = A2AAgentInfo("remote", "Peer", "https://peer.invalid/api")

    expected_error = asyncio.CancelledError if cancelled else RuntimeError
    with pytest.raises(expected_error):
        await a2a.invoke_native_a2a(
            info, "Inspect", scope=scope, runtime_metadata={}, user_context={}, timeout=1,
            close_timeout=.1, batch_slots=slots, manager=manager,
        )

    client.assert_not_called()
    assert not slots.locked()
    assert not scope._closers
