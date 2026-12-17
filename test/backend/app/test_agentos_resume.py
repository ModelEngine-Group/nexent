# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import asyncio
import json
from datetime import datetime, timezone
from threading import Event
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException
from redis.exceptions import ConnectionError, ResponseError, TimeoutError as RedisTimeoutError
from sqlalchemy.exc import SQLAlchemyError

from agentos.protocol import AgentResume, AgentRunLookup, AgentRunReference, AgentStop, CompatibilityStop
from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.redis import agent_events
from infrastructure.redis.agent_events import RunJournal
from runtime.agentos.lifecycle import commands as resume

RUN_ID = "a" * 32
ACTOR = ServicePrincipal("actor", "tenant")


@pytest.mark.asyncio
async def test_async_journal_reads_can_exceed_previous_cap_and_close_cleanly(mocker):
    blocked = asyncio.Event()
    async def blocked_read(*_args, **_kwargs):
        await blocked.wait()
    client = AsyncMock()
    client.xread.side_effect = blocked_read
    client_factory = mocker.patch.object(agent_events.Redis, "from_url", return_value=client)
    follower = agent_events.JournalFollower()
    tasks = [asyncio.create_task(follower.wait("stream", "1-0")) for _ in range(201)]
    try:
        await asyncio.sleep(0)
        assert client.xread.await_count == len(tasks)
        assert "max_connections" not in client_factory.call_args.kwargs
        tasks[0].cancel()
        with pytest.raises(asyncio.CancelledError):
            await tasks[0]
        client.xread.side_effect = None
        client.xread.return_value = [("stream", [("2-0", {"kind": "terminal"})])]
        assert await follower.wait("stream", "1-0") == [("2-0", {"kind": "terminal"})]
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await follower.close()
    client.aclose.assert_awaited_once()


@pytest.mark.asyncio
async def test_legacy_resume_has_a_signed_lifecycle_route_without_startup(mocker):
    import httpx
    from fastapi import FastAPI
    from starlette.responses import JSONResponse

    from agentos.protocol import AgentLegacyResume, AgentOperation
    from contracts.constants import environment
    from contracts.errors.exceptions import ForbiddenError
    from infrastructure.agentos_client import AgentOSClient
    from runtime.agentos.conversation import legacy_replay as legacy_resume
    from runtime.agentos.middleware import AgentOSMiddleware

    async def replay(conversation_id, actor, *, workbench):
        assert conversation_id == 42 and workbench is True
        if actor != ACTOR:
            raise ForbiddenError("Conversation is not accessible to the current identity")
        return JSONResponse({"status": "completed"})

    handler = mocker.patch.object(legacy_resume, "resume_legacy_conversation", side_effect=replay)
    mocker.patch.object(environment, "JWT_SECRET", "synthetic-legacy-resume-key")
    app = FastAPI(root_path="/api")
    app.add_middleware(AgentOSMiddleware)
    app.include_router(resume.create_run_lifecycle_router())
    transport = httpx.ASGITransport(app=app)
    agentos = AgentOSClient("http://runtime", lambda **kwargs: httpx.AsyncClient(transport=transport, **kwargs))
    payload = AgentLegacyResume(conversation_id=42, workbench=True)
    async with httpx.AsyncClient(transport=transport, base_url="http://runtime") as client:
        unsigned = await client.post(f"/api{AgentOperation.RESUME_LEGACY.value}", json=payload.model_dump())
        assert unsigned.status_code == 401
    handler.assert_not_called()

    result = await agentos.resume_legacy(payload, ACTOR.user_id, ACTOR.tenant_id)
    assert result.status_code == 200
    assert b"".join([chunk async for chunk in result.body_iterator]) == b'{"status":"completed"}'
    denied = await agentos.resume_legacy(payload, ACTOR.user_id, "other")
    assert denied.status_code == 403
    await denied.background()


@pytest.mark.asyncio
async def test_signed_inspect_supports_owned_terminal_message_reference(mocker):
    import httpx
    from fastapi import FastAPI

    from agentos.protocol import AgentMessageRunLookup, AgentOperation
    from contracts.constants import environment
    from agentos.errors import RuntimeUpstreamError
    from infrastructure.agentos_client import AgentOSClient
    from runtime.agentos.middleware import AgentOSMiddleware

    def read(conversation_id, assistant_message_id, user_id, tenant_id):
        assert (conversation_id, assistant_message_id) == (42, 61)
        if (user_id, tenant_id) != (ACTOR.user_id, ACTOR.tenant_id):
            raise PermissionError
        return RUN_ID, {
            "conversation_id": 42, "assistant_message_id": 61, "status": "failed",
            "cancellation_requested": False,
        }

    async def control_io(_task, function, *args, **kwargs):
        return function(*args, **kwargs)

    mocker.patch.object(environment, "JWT_SECRET", "synthetic-inspect-terminal-key")
    mocker.patch.object(resume, "_control_io", side_effect=control_io)
    lookup = mocker.patch.object(resume, "read_terminal_execution_for_message", side_effect=read)
    app = FastAPI(root_path="/api")
    app.add_middleware(AgentOSMiddleware)
    app.include_router(resume.create_run_lifecycle_router())
    transport = httpx.ASGITransport(app=app)
    agentos = AgentOSClient("http://runtime", lambda **kwargs: httpx.AsyncClient(transport=transport, **kwargs))
    message = AgentMessageRunLookup(conversation_id=42, assistant_message_id=61)

    async with httpx.AsyncClient(transport=transport, base_url="http://runtime") as client:
        response = await client.post(f"/api{AgentOperation.INSPECT.value}", json=message.model_dump())
        assert response.status_code == 401
    lookup.assert_not_called()

    result = await agentos.inspect_run(message, ACTOR.user_id, ACTOR.tenant_id)
    assert (result.run_id, result.conversation_id, result.assistant_message_id, result.status) == (RUN_ID, 42, 61, "failed")
    with pytest.raises(RuntimeUpstreamError) as denied:
        await agentos.inspect_run(message, ACTOR.user_id, "other")
    assert denied.value.status_code == 404


@pytest.mark.asyncio
async def test_scheduler_reads_recovery_cutoff_through_the_signed_route(mocker):
    import httpx
    from fastapi import FastAPI

    from agentos.protocol import AgentOperation
    from contracts.constants import environment
    from agentos.errors import RuntimeUpstreamError
    from infrastructure.agentos_identity import sign_call
    from infrastructure.agentos_client import AgentOSClient
    from runtime.agentos.middleware import AgentOSMiddleware

    mocker.patch.object(environment, "JWT_SECRET", "synthetic-recovery-status-key")
    app = FastAPI(root_path="/api")
    app.add_middleware(AgentOSMiddleware)
    app.include_router(resume.create_run_lifecycle_router())
    transport = httpx.ASGITransport(app=app)
    agentos = AgentOSClient("http://runtime", lambda **kwargs: httpx.AsyncClient(transport=transport, **kwargs))
    lost = Event()
    app.state.sandbox_coordinator = SimpleNamespace(lost_coordination=lost)
    app.state.sandbox_restart_cutoff = None
    assert (await agentos.recovery_status()).restart_cutoff is None

    cutoff = datetime(2026, 11, 20, tzinfo=timezone.utc)
    app.state.sandbox_restart_cutoff = cutoff
    assert (await agentos.recovery_status()).restart_cutoff == cutoff

    operation = AgentOperation.RECOVERY_STATUS
    token = sign_call(operation, b"{}", ACTOR)
    async with httpx.AsyncClient(transport=transport, base_url="http://runtime") as client:
        denied = await client.post(f"/api{operation.value}", content=b"{}", headers={"Authorization": f"Bearer {token}"})
    assert denied.status_code == 401

    lost.set()
    with pytest.raises(RuntimeUpstreamError) as unavailable:
        await agentos.recovery_status()
    assert unavailable.value.status_code == 503


@pytest.mark.asyncio
async def test_standard_stop_dispatches_signed_debug_id_without_conversation_scope(mocker):
    import httpx
    from fastapi import FastAPI

    from agentos.protocol import AgentOperation
    from contracts.constants import environment
    from infrastructure.agentos_identity import sign_call
    from infrastructure.agentos_client import AgentOSClient
    from runtime.agentos.debug import ownership as debug
    from runtime.agentos.middleware import AgentOSMiddleware

    mocker.patch.object(environment, "JWT_SECRET", "synthetic-debug-stop-key")
    stopped = {"status": "success", "message": "stopped"}
    cancel = mocker.patch.object(debug, "stop_agentos_debug", return_value=stopped)
    persisted = mocker.patch.object(resume, "read_execution")
    app = FastAPI(root_path="/api")
    app.add_middleware(AgentOSMiddleware)
    app.include_router(resume.create_run_lifecycle_router())
    transport = httpx.ASGITransport(app=app)
    agentos = AgentOSClient("http://runtime", lambda **kwargs: httpx.AsyncClient(transport=transport, **kwargs))
    debug_id = f"debug-{RUN_ID}"
    assert await agentos.stop_debug_run(debug_id, ACTOR.user_id, ACTOR.tenant_id) == stopped
    cancel.assert_awaited_once_with(debug_id, ACTOR)
    persisted.assert_not_called()

    async with httpx.AsyncClient(transport=transport, base_url="http://runtime") as client:
        path = f"/api{AgentOperation.STOP.value}"
        unsigned = await client.post(path, json={"run_id": debug_id})
        assert unsigned.status_code == 401
        for invalid in ('"conversation_id":42', '"prevent_start":true'):
            body = f'{{"run_id":"{debug_id}",{invalid}}}'.encode()
            token = sign_call(AgentOperation.STOP, body, ACTOR)
            result = await client.post(path, content=body, headers={"Authorization": f"Bearer {token}"})
            assert result.status_code == 422
    cancel.assert_awaited_once()
    persisted.assert_not_called()


@pytest.fixture
def journal(mocker):
    async def control_io(_task, function, *args, **kwargs):
        return function(*args, **kwargs)

    mocker.patch.object(resume, "_control_io", side_effect=control_io)
    mocker.patch.object(resume, "conversation_belongs_to", return_value=True)
    mocker.patch.object(resume, "read_execution", return_value=None)
    mocker.patch.object(resume, "runtime_state_service", MagicMock(enabled=True))
    return mocker.patch.object(resume, "RunJournal", autospec=True).return_value


@pytest.mark.parametrize("error,status,code", [
    (PermissionError, 404, "AGENTOS_RUN_NOT_FOUND"),
    (SQLAlchemyError, 503, "AGENTOS_EXECUTION_STORE_UNAVAILABLE"),
])
async def test_execution_store_failures_do_not_fall_back_to_journal(journal, mocker, error, status, code):
    active = mocker.patch.object(resume, "active_execution", side_effect=error)
    resume.read_execution.side_effect = error
    for operation, payload in (
        (resume.find_active, CompatibilityStop(conversation_id=42)),
        (resume.inspect_run, AgentRunLookup(run_id=RUN_ID, conversation_id=42)),
    ):
        with pytest.raises(HTTPException) as exc:
            await operation(payload, ACTOR)
        assert exc.value.status_code == status
        assert exc.value.detail == {"code": code}
    active.assert_called_once_with(42, ACTOR.user_id, ACTOR.tenant_id)
    resume.conversation_belongs_to.assert_not_called()
    journal.run_state.assert_not_called()


async def test_stop_requires_conversation_for_prevent_start(journal):
    with pytest.raises(HTTPException) as exc:
        await resume.stop_run(AgentStop(run_id=RUN_ID, prevent_start=True), ACTOR)
    assert exc.value.status_code == 422
    assert exc.value.detail == {"code": "AGENTOS_INVALID_REQUEST"}
    resume.read_execution.assert_not_called()
    journal.run_state.assert_not_called()


@pytest.mark.parametrize("tail,cursor", [("0-1", None), ("17-0", f"{RUN_ID}:17"), (None, None)])
async def test_durable_receipt_remains_authoritative_if_journal_is_unavailable(journal, tail, cursor):
    resume.read_execution.return_value = {
        "conversation_id": 42, "status": "completed", "assistant_message_id": 61,
        "cancellation_requested": False,
    }
    if tail is None:
        journal.run_state.side_effect = ConnectionError("unavailable")
    else:
        journal.run_state.return_value = (tail, "running", True)

    result = await resume.inspect_run(AgentRunLookup(run_id=RUN_ID), ACTOR)

    assert result.status == "completed"
    assert result.assistant_message_id == 61
    assert result.latest_event_id == cursor
    assert result.cancellation_requested is False


@pytest.mark.parametrize("events,tail,status", [
    ([], [], 404),
    ([("3-0", {"kind": "chunk", "data": "data: skipped\n\n"})], [("3-0", {"kind": "chunk"})], 410),
])
async def test_replay_rejects_missing_or_discontinuous_snapshot_before_streaming(journal, events, tail, status):
    journal.replay.return_value = ([("1-0", {"kind": "chunk"})], events, tail)
    with pytest.raises(HTTPException) as exc:
        await resume.resume_run(
            AgentResume(conversation_id=42, run_id=RUN_ID, after_event_id=f"{RUN_ID}:1"), ACTOR,
        )
    assert exc.value.status_code == status
    assert exc.value.detail["code"] == (
        "AGENTOS_RUN_NOT_FOUND" if status == 404 else "AGENTOS_CURSOR_UNAVAILABLE"
    )
    journal.wait.assert_not_called()


@pytest.mark.parametrize("follow,code", [
    (None, "AGENTOS_CURSOR_UNAVAILABLE"),
    ([("2-0", {"kind": "chunk", "data": "data: skipped\n\n"})], "AGENTOS_CURSOR_UNAVAILABLE"),
    (ResponseError("unavailable"), "AGENTOS_EVENT_STORE_UNAVAILABLE"),
])
async def test_resume_reports_errors_after_an_idle_poll_as_sse(journal, follow, code):
    start = ("0-1", {"kind": "start"})
    journal.replay.return_value = ([start], [], [start])
    journal.wait.side_effect = [[], follow]

    response = await resume.resume_run(AgentResume(conversation_id=42, run_id=RUN_ID), ACTOR)

    assert [chunk async for chunk in response.body_iterator] == [
        f'event: agentos_error\ndata: {{"code": "{code}"}}\n\n',
    ]
    assert [call.args for call in journal.wait.await_args_list] == [("0-1",), ("0-1",)]
    assert all(call.args[0] != "agentos-resume-follow" for call in resume._control_io.await_args_list)


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [
    ConnectionError("Too many connections"), ConnectionError("max number of clients reached"),
    RedisTimeoutError("private server diagnostics"),
])
async def test_redis_async_connection_failure_has_a_retryable_stream_error(journal, error):
    start = ("0-1", {"kind": "start"})
    journal.replay.return_value = ([start], [], [start])
    journal.wait.side_effect = error

    response = await resume.resume_run(AgentResume(conversation_id=42, run_id=RUN_ID), ACTOR)
    frame, = [chunk async for chunk in response.body_iterator]

    assert frame.startswith("event: agentos_error\ndata: ")
    payload = json.loads(frame.split("\ndata: ", 1)[1])
    assert payload["code"] == "AGENTOS_REDIS_ASYNC_CONNECTION_UNAVAILABLE"
    assert payload["retryable"] is True
    assert "asynchronous Redis connection" in payload["message"]
    assert str(error) not in frame


@pytest.mark.asyncio
@pytest.mark.parametrize("old,new", [
    ("RUNTIME_CAPACITY_FULL", "THREAD_POOL_CAPACITY_FULL"), ("RUNTIME_QUEUE_TIMEOUT", "THREAD_POOL_QUEUE_TIMEOUT"),
])
async def test_replay_normalizes_retained_thread_pool_error_codes(journal, old, new):
    start = ("0-1", {"kind": "start"})
    terminal = ("1-0", {"kind": "terminal", "status": "failed", "error_code": old})
    journal.replay.return_value = ([start], [terminal], [terminal])

    response = await resume.resume_run(AgentResume(conversation_id=42, run_id=RUN_ID), ACTOR)

    frame, = [chunk async for chunk in response.body_iterator]
    assert json.loads(frame.split("\ndata: ", 1)[1])["error_code"] == new


async def test_resume_at_terminal_cursor_does_not_keep_following(journal):
    terminal = ("5-0", {"kind": "terminal", "status": "completed"})
    journal.replay.return_value = ([terminal], [], [terminal])

    response = await resume.resume_run(
        AgentResume(conversation_id=42, run_id=RUN_ID, after_event_id=f"{RUN_ID}:5"), ACTOR,
    )

    assert response.headers["X-AgentOS-Replay-Count"] == "0"
    assert [chunk async for chunk in response.body_iterator] == []
    journal.wait.assert_not_called()


@pytest.mark.asyncio
async def test_resume_replays_after_cursor_then_follows(journal):
    journal.replay.return_value = (
        [("1-0", {"kind": "chunk", "data": "data: before\n\n"})],
        [("2-0", {"kind": "chunk", "data": "data: replay\n\n"})],
        [("2-0", {"kind": "chunk", "data": "data: replay\n\n"})],
    )
    journal.wait.side_effect = [[], [], [("3-0", {"kind": "terminal", "status": "completed"})]]
    result = await resume.resume_run(
        AgentResume(conversation_id=42, run_id=RUN_ID, after_event_id=f"{RUN_ID}:1"), ACTOR,
    )
    assert [part async for part in result.body_iterator] == [
        f"id: {RUN_ID}:2\ndata: replay\n\n",
        f'id: {RUN_ID}:3\nevent: agentos_terminal\ndata: {{"status": "completed"}}\n\n',
    ]
    journal.replay.assert_called_once_with("1-0")
    assert [call.args for call in journal.wait.await_args_list] == [("2-0",)] * 3
    resume.conversation_belongs_to.assert_called_once_with(42, user_id="actor", tenant_id="tenant")


@pytest.mark.asyncio
async def test_replay_count_excludes_the_terminal_frame(journal):
    first = ("1-0", {"kind": "chunk", "data": "data: answer\n\n"})
    terminal = ("2-0", {"kind": "terminal", "status": "completed"})
    journal.replay.return_value = ([("0-1", {"kind": "start"})], [first, terminal], [terminal])

    result = await resume.resume_run(AgentResume(conversation_id=42, run_id=RUN_ID), ACTOR)

    assert result.headers["X-AgentOS-Replay-Count"] == "1"
    assert len([part async for part in result.body_iterator]) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(("owned", "after", "status", "code"), [
    (False, None, 404, "AGENTOS_RUN_NOT_FOUND"),
    (True, f"{'b' * 32}:1", 409, "AGENTOS_CURSOR_RUN_MISMATCH"),
    (True, f"{RUN_ID}:1", 410, "AGENTOS_CURSOR_UNAVAILABLE"),
])
async def test_resume_rejects_invalid_scope_or_cursor(journal, owned, after, status, code):
    resume.conversation_belongs_to.return_value = owned
    journal.replay.return_value = ([], [], [("5-0", {"kind": "terminal", "status": "failed"})])
    with pytest.raises(HTTPException) as exc:
        await resume.resume_run(AgentResume(conversation_id=42, run_id=RUN_ID, after_event_id=after), ACTOR)
    assert exc.value.status_code == status
    assert exc.value.detail == {"code": code}
    if status != 410:
        journal.replay.assert_not_called()
    journal.wait.assert_not_called()


def test_journal_key_binds_all_scope_fields():
    first = RunJournal("tenant", "user", 42, RUN_ID)
    assert len({
        first.key,
        RunJournal("other", "user", 42, RUN_ID).key,
        RunJournal("tenant", "other", 42, RUN_ID).key,
        RunJournal("tenant", "user", 43, RUN_ID).key,
        RunJournal("tenant", "user", 42, "b" * 32).key,
    }) == 5


@pytest.mark.asyncio
async def test_legacy_channel_records_complete_sse_frames(mocker):
    from infrastructure import agent_stream_channels as channels

    async def control_io(_task, function, *args, **_kwargs):
        return function(*args)

    mocker.patch.object(channels, "run_blocking", side_effect=control_io)
    mocker.patch.object(channels, "runtime_state_service", MagicMock(append_stream_event_async=AsyncMock()))
    journal = mocker.patch.object(channels, "RunJournal").return_value
    journal.run_id = RUN_ID
    channel = channels.StreamingChannel(42, "actor")

    assert await channel.start_journal("tenant", RUN_ID) == RUN_ID
    await channel.publish("event: stream_status\n")
    journal.append.assert_not_called()
    await channel.publish("data: payload\n\n")
    journal.append.assert_called_once_with(1, "event: stream_status\ndata: payload\n\n")
    await channel.finish_journal("completed")
    await channel.finish_journal("completed")
    journal.finish.assert_called_once_with(2, "completed")


@pytest.mark.asyncio
async def test_legacy_channel_marks_gap_and_keeps_serving_when_journal_fails(mocker):
    from infrastructure import agent_stream_channels as channels

    async def control_io(_task, function, *args, **_kwargs):
        return function(*args)

    mocker.patch.object(channels, "run_blocking", side_effect=control_io)
    legacy_append = AsyncMock()
    mocker.patch.object(channels, "runtime_state_service", MagicMock(append_stream_event_async=legacy_append))
    journal = mocker.patch.object(channels, "RunJournal").return_value
    journal.run_id = RUN_ID
    journal.append.side_effect = ConnectionError("event store disconnected")
    channel = channels.StreamingChannel(42, "actor")

    await channel.start_journal("tenant", RUN_ID)
    await channel.publish("data: first\n\n")
    await channel.publish("data: second\n\n")
    await channel.finish_journal("completed")

    assert legacy_append.await_count == 2
    journal.append.assert_called_once_with(1, "data: first\n\n")
    journal.finish.assert_called_once_with(3, "completed")


@pytest.mark.asyncio
@pytest.mark.parametrize(("request_stop", "tail", "status", "cursor", "requested"), [
    (False, ("0-1", "starting", False), "starting", None, False),
    (True, ("7-0", "running", True), "running", f"{RUN_ID}:7", True),
    (True, ("8-0", "completed", False), "completed", f"{RUN_ID}:8", False),
])
async def test_run_state_returns_status_and_exact_cursor(journal, request_stop, tail, status, cursor, requested):
    journal.run_state.return_value = tail
    payload = AgentRunReference(conversation_id=42, run_id=RUN_ID)
    result = await resume.run_state(payload, ACTOR, request_stop=request_stop)

    assert (result.run_id, result.status, result.latest_event_id, result.cancellation_requested) == (
        RUN_ID, status, cursor, requested,
    )
    resume.RunJournal.assert_called_once_with("tenant", "actor", 42, RUN_ID)
    journal.run_state.assert_called_once_with(request_stop=request_stop)


@pytest.mark.asyncio
@pytest.mark.parametrize(("owned", "enabled", "error", "status", "code"), [
    (False, True, None, 404, "AGENTOS_RUN_NOT_FOUND"),
    (True, True, None, 404, "AGENTOS_RUN_NOT_FOUND"),
    (True, False, None, 503, "AGENTOS_EVENT_STORE_UNAVAILABLE"),
    (True, True, ConnectionError("Redis disconnected"), 503, "AGENTOS_EVENT_STORE_UNAVAILABLE"),
])
async def test_stop_denial_has_no_conversation_wide_fallback(journal, owned, enabled, error, status, code):
    resume.conversation_belongs_to.return_value = owned
    resume.runtime_state_service.enabled = enabled
    journal.run_state.side_effect = error
    journal.run_state.return_value = None

    with pytest.raises(HTTPException) as exc:
        await resume.run_state(AgentRunReference(conversation_id=42, run_id=RUN_ID), ACTOR, request_stop=True)
    assert (exc.value.status_code, exc.value.detail) == (status, {"code": code})
    assert journal.run_state.call_count == int(owned and enabled)
    resume.runtime_state_service.set_cancel_signal.assert_not_called()


@pytest.mark.asyncio
async def test_durable_status_returns_resolved_versions_without_redis(journal):
    from agentos.protocol import AgentRunLookup

    resume.runtime_state_service.enabled = False
    resume.read_execution.return_value = {
        "conversation_id": 42, "status": "completed", "assistant_message_id": 97,
        "cancellation_requested": False,
        "resource_versions": {"agent_id": 9, "agent_version_no": 3, "model_id": 8, "model_revision": "2026-11-10"},
    }

    result = await resume.run_state(AgentRunLookup(run_id=RUN_ID), ACTOR)

    assert (result.conversation_id, result.status, result.latest_event_id, result.assistant_message_id) == (
        42, "completed", None, 97,
    )
    assert result.resource_versions.agent_version_no == 3
    assert result.resource_versions.model_revision == "2026-11-10"
    resume.read_execution.assert_called_once_with(RUN_ID, "actor", "tenant", None, request_stop=False, prevent_start=False)
    journal.run_state.assert_not_called()
