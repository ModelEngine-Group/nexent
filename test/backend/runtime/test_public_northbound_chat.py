# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, sentinel
from uuid import UUID

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import JSONResponse, StreamingResponse

from web.server.exception_handlers import register_exception_handlers
from agentos.protocol import (
    AgentActiveRun,
    AgentResume,
    AgentRunReference,
    AgentStop,
    CompatibilityStop,
)
from contracts.constants import environment
from contracts.errors.exceptions import LimitExceededError, NorthboundStopInProgressError
from agentos.errors import RuntimeServiceTimeoutError, RuntimeServiceUnavailableError, RuntimeUpstreamError
from agentos.northbound.chat import NorthboundChatAudit, NorthboundChatPreparation, NorthboundChatRequest
from permission.identity.downstream import IDENTITY_HEADER, sign_identity
from permission.identity.middleware import GatewayIdentityMiddleware
from agentos.identity import ServicePrincipal
from infrastructure.rdb import conversation_message_write
from contracts.system.settings_catalog import DEFAULT_CATALOG
from nexent.core.concurrency.errors import ThreadCapacityExceeded, ThreadQueueTimedOut
from runtime.agentos.northbound import ingress as northbound_ingress
from runtime.api.northbound import chat as northbound_chat

ACTOR = ServicePrincipal("actor", "tenant")
RUN_ID = "a" * 32
REFERENCE = AgentRunReference(conversation_id=42, run_id=RUN_ID)


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(environment, "JWT_SECRET", "test-northbound-runtime-chat")
    app = FastAPI(root_path="/api")
    app.include_router(northbound_chat.router)
    app.add_middleware(GatewayIdentityMiddleware, audience="runtime", required=True)
    return TestClient(app)


def headers(method, path, *, query=b"", audience="runtime", kind="api_key"):
    identity = {"kind": kind, "user_id": ACTOR.user_id, "tenant_id": ACTOR.tenant_id, "token_id": 17}
    return {
        IDENTITY_HEADER: sign_identity(identity, audience, method, path, query),
        "X-Request-Id": "request-123",
    }


@pytest.mark.parametrize("prefix", ["/nb/v1/chat", "/api/nb/v1/chat"])
def test_both_northbound_paths_require_runtime_api_key_and_forward_request(client, monkeypatch, prefix):
    run = AsyncMock(return_value=JSONResponse({"admitted": True}))
    monkeypatch.setattr(northbound_chat, "run_northbound_chat", run)
    path = prefix + "/run"
    body = {"agent_name": "agent", "query": "hello", "stream_cursor": True, "final_answer_mode": "delta"}

    assert client.post(path, json=body).status_code == 401
    assert client.post(path, json=body, headers=headers("POST", path, audience="management")).status_code == 401
    assert client.post(path, json=body, headers=headers("POST", path, kind="session")).status_code == 401
    response = client.post(path, json=body, headers={**headers("POST", path), "Idempotency-Key": "one"})

    assert response.status_code == 200
    run.assert_awaited_once_with(
        NorthboundChatPreparation(chat=NorthboundChatRequest.model_validate(body), idempotency_key="one"),
        ACTOR, "request-123", 17,
    )


@pytest.mark.parametrize("prefix", ["/nb/v1/chat", "/api/nb/v1/chat"])
@pytest.mark.parametrize(
    ("conversation_id", "resource", "scope", "message"),
    [
        pytest.param(
            None, "conversations", "user",
            "You have reached your conversation limit (1). Delete an existing conversation before creating a new one.",
            id="conversation-count",
        ),
        pytest.param(
            42, "conversation_turns", "conversation",
            "This conversation has reached its turn limit (1). Start a new conversation to continue.",
            id="turn-count",
        ),
    ],
)
def test_northbound_run_explains_conversation_quota(client, mocker, prefix, conversation_id, resource, scope, message):
    register_exception_handlers(client.app)
    snapshot = DEFAULT_CATALOG.build_snapshot({
        **DEFAULT_CATALOG.defaults, "MAX_CONVERSATION_TURNS": 1, "MAX_CONVERSATIONS_PER_USER": 1,
    })
    mocker.patch.object(conversation_message_write, "get_config_snapshot", return_value=snapshot)
    session = Mock()
    session.scalar.return_value = 1

    async def prepare(payload, actor):
        if payload.chat.conversation_id is None:
            conversation_message_write.enforce_user_conversation_limit(session, actor.user_id)
        else:
            conversation_message_write.enforce_conversation_turn_limit(
                session, payload.chat.conversation_id, "user", actor.user_id,
            )

    mocker.patch.object(northbound_ingress, "prepare_northbound_chat", side_effect=prepare)
    start = mocker.patch.object(northbound_ingress, "open_staged_conversation")
    path = prefix + "/run"
    response = client.post(
        path, json={"agent_name": "agent", "query": "hello", "conversation_id": conversation_id},
        headers=headers("POST", path),
    )

    assert response.status_code == 429
    assert response.json() == {
        "code": "120104", "message": message,
        "details": {"resource": resource, "scope": scope, "limit": 1, "current_count": 1},
    }
    assert "conversation_id" not in response.headers
    start.assert_not_awaited()


@pytest.mark.parametrize("prefix", ["/nb/v1/chat", "/api/nb/v1/chat"])
def test_stop_preserves_accepted_metadata_and_polling_response(client, monkeypatch, prefix):
    stop = AsyncMock(side_effect=NorthboundStopInProgressError())
    monkeypatch.setattr(northbound_chat, "stop_northbound_chat", stop)
    path = prefix + "/stop/42"
    query = "meta_data=%7B%22source%22%3A%22suite%22%7D"

    response = client.get(path + "?" + query, headers=headers("GET", path, query=query.encode()))

    assert response.status_code == 409
    assert response.headers["retry-after"] == "1"
    assert response.json()["code"] == "NORTHBOUND_STOP_IN_PROGRESS"
    stop.assert_awaited_once_with(42, ACTOR, "request-123", 17, {"source": "suite"})


def test_runtime_assigns_request_id_when_northbound_client_omits_it(client, mocker):
    path = "/nb/v1/chat/run"
    signed = headers("POST", path)
    signed.pop("X-Request-Id")
    run = mocker.patch.object(northbound_chat, "run_northbound_chat", return_value=JSONResponse({"admitted": True}))

    response = client.post(path, json={"agent_name": "agent", "query": "hello"}, headers=signed)

    assert response.status_code == 200
    run.assert_awaited_once()
    _, actor, request_id, token_id = run.await_args.args
    assert (actor, token_id) == (ACTOR, 17)
    assert UUID(request_id).version == 4


@pytest.mark.asyncio
@pytest.mark.parametrize("limited", [False, True])
async def test_replay_charges_tenant_locally_without_constructing_management_client(mocker, limited):
    prepare = mocker.patch.object(northbound_ingress, "prepare_northbound_chat")
    limit = mocker.patch.object(northbound_ingress, "check_and_consume_rate_limit",
                                side_effect=LimitExceededError("limit") if limited else None)
    replay = mocker.patch.object(northbound_ingress, "resume_conversation", return_value=JSONResponse({"replayed": True}))
    request = NorthboundChatPreparation(chat=NorthboundChatRequest(
        agent_name="agent", query="", conversation_id=42, replay_cursor=f"{RUN_ID}:2",
    ))

    if limited:
        with pytest.raises(HTTPException) as error:
            await northbound_ingress.run_northbound_chat(request, ACTOR, "request-123", 17)
        assert error.value.status_code == 429
        replay.assert_not_awaited()
    else:
        response = await northbound_ingress.run_northbound_chat(request, ACTOR, "request-123", 17)
        assert response.headers["conversation_id"] == "42"
        assert response.headers["x-request-id"] == "request-123"
        replay.assert_awaited_once_with(AgentResume(conversation_id=42, run_id=RUN_ID, after_event_id=f"{RUN_ID}:2"), ACTOR)
    limit.assert_awaited_once_with("tenant")
    prepare.assert_not_called()


@pytest.mark.asyncio
async def test_runtime_stops_pending_run_and_reconciles_exact_generation(mocker):
    turn = SimpleNamespace(reference=REFERENCE)
    lookup = mocker.patch.object(northbound_ingress, "_pending_turn", side_effect=[turn, turn, None])
    reconcile = mocker.patch.object(northbound_ingress, "reconcile_turn")
    record = mocker.patch.object(northbound_ingress, "_record")
    prepare = mocker.patch.object(northbound_ingress, "prepare_northbound_chat")
    mocker.patch.object(northbound_ingress, "find_active", return_value=AgentActiveRun(run_id=None))
    stop = mocker.patch.object(northbound_ingress, "stop_run", return_value=SimpleNamespace(cancellation_requested=True))

    result = await northbound_ingress.stop_northbound_chat(42, ACTOR, "request-123", 17, {"source": "suite"})

    assert result == {
        "message": "successfully stopped agent run for user_id actor, run_id 42",
        "data": 42, "requestId": "request-123",
    }
    assert [call.args for call in lookup.await_args_list] == [(42, ACTOR)] * 3
    stop.assert_awaited_once_with(AgentStop(conversation_id=42, run_id=RUN_ID, prevent_start=True), ACTOR)
    reconcile.assert_awaited_once_with(turn)
    assert record.await_args.args[0].metadata == {"source": "suite"}
    prepare.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(("mode", "cursor"), [("complete", False), ("delta", True)])
async def test_prepared_run_preserves_stream_mode_and_releases_reservation(monkeypatch, mode, cursor):
    staged = SimpleNamespace(snapshot=REFERENCE, created=False)
    manager = SimpleNamespace(
        prepare_northbound_chat=AsyncMock(return_value=SimpleNamespace(conversation=staged, reservation_key="reserved")),
    )
    audit_call = AsyncMock()
    monkeypatch.setattr(northbound_ingress, "_record", audit_call)
    run = AsyncMock(return_value=JSONResponse({"accepted": True}))
    monkeypatch.setattr(northbound_ingress, "prepare_northbound_chat", manager.prepare_northbound_chat)
    monkeypatch.setattr(northbound_ingress, "open_staged_conversation", run)
    request = NorthboundChatPreparation(chat=NorthboundChatRequest(
        agent_name="agent", query="hello", final_answer_mode=mode, stream_cursor=cursor, meta_data={"trace": "test"},
    ))

    response = await northbound_ingress.run_northbound_chat(request, ACTOR, "request-123", 17)

    assert response.headers["x-request-id"] == "request-123"
    assert response.headers["conversation_id"] == "42"
    run.assert_awaited_once_with(staged, ACTOR, include_journal_controls=cursor, complete_answer=mode == "complete")
    manager.prepare_northbound_chat.assert_awaited_once_with(request, ACTOR)
    audit, actor = audit_call.await_args.args
    assert (audit.operation, audit.reservation_key, audit.metadata, audit.accepted, audit.token_id) == (
        "run_chat", "reserved", {"trace": "test"}, True, 17,
    )
    assert actor == ACTOR


@pytest.mark.parametrize(("failure", "status"), [
    (RuntimeServiceTimeoutError("timeout"), 504),
    (RuntimeServiceUnavailableError("offline"), 502),
    (RuntimeUpstreamError(401, b"internal authorization", {}), 502),
    (RuntimeUpstreamError(429, b"limited", {"Retry-After": "2"}), 429),
])
@pytest.mark.parametrize("operation", ["run", "stop"])
def test_runtime_gateway_maps_northbound_failures(client, mocker, failure, status, operation):
    if operation == "run":
        forward = mocker.patch.object(northbound_chat, "run_northbound_chat", side_effect=failure)
        path = "/nb/v1/chat/run"
        response = client.post(path, json={"agent_name": "agent", "query": "hello"}, headers=headers("POST", path))
    else:
        forward = mocker.patch.object(northbound_chat, "stop_northbound_chat", side_effect=failure)
        path = "/nb/v1/chat/stop/42"
        response = client.get(path + "?meta_data=malformed", headers=headers("GET", path, query=b"meta_data=malformed"))
        forward.assert_awaited_once_with(42, ACTOR, "request-123", 17, None)

    assert response.status_code == status
    forward.assert_awaited_once()
    if status == 429:
        assert response.content == b"limited"
        assert response.headers["retry-after"] == "2"
    if isinstance(failure, RuntimeUpstreamError) and failure.status_code == 401:
        assert response.json() == {"detail": "Conversation service is unavailable"}


def test_northbound_run_returns_thread_pool_capacity_error(client, mocker):
    path = "/nb/v1/chat/run"
    mocker.patch.object(northbound_chat, "run_northbound_chat",
                        side_effect=ThreadCapacityExceeded("agent-run", 16, 8))

    response = client.post(path, json={"agent_name": "agent", "query": "hello"}, headers=headers("POST", path))

    assert response.status_code == 429
    assert response.headers["retry-after"] == "1"
    assert response.json() == {
        "code": "THREAD_POOL_CAPACITY_FULL", "message": "The thread pool is at capacity.", "retryable": True,
    }


@pytest.mark.parametrize(("phase", "failure", "status"), [
    ("lookup", ThreadQueueTimedOut("control-io", 2.5), 429),
    ("reconcile", ThreadQueueTimedOut("control-io", 2.5), 429),
    ("lookup", SQLAlchemyError("database unavailable"), 502),
    ("reconcile", SQLAlchemyError("database unavailable"), 502),
])
def test_northbound_stop_distinguishes_queue_timeout_from_admission_store_failure(client, mocker, phase, failure, status):
    pending = SimpleNamespace(reference=REFERENCE)
    lookup = mocker.patch.object(northbound_ingress, "run_blocking", return_value=pending)
    reconcile = mocker.patch.object(northbound_ingress, "reconcile_turn")
    (lookup if phase == "lookup" else reconcile).side_effect = failure
    mocker.patch.object(northbound_ingress, "find_active", return_value=AgentActiveRun(run_id=None))
    stop = mocker.patch.object(northbound_ingress, "stop_run")
    record = mocker.patch.object(northbound_ingress, "_record")
    path = "/nb/v1/chat/stop/42"

    response = client.get(path, headers=headers("GET", path))

    assert response.status_code == status
    if status == 429:
        assert response.headers["retry-after"] == "3"
        assert response.json() == {
            "code": "THREAD_POOL_QUEUE_TIMEOUT", "message": "Thread pool queue wait timed out.", "retryable": True,
        }
    else:
        assert response.json() == {"detail": "Conversation admission state is unavailable"}
    if phase == "lookup":
        stop.assert_not_awaited()
        reconcile.assert_not_awaited()
    else:
        stop.assert_awaited_once_with(AgentStop(conversation_id=42, run_id=RUN_ID, prevent_start=True), ACTOR)
        reconcile.assert_awaited_once_with(pending)
    record.assert_not_awaited()


def test_invalid_replay_receives_bad_request_before_management(client):
    path = "/nb/v1/chat/run"
    response = client.post(path, json={"agent_name": "agent", "query": "", "replay_cursor": f"{RUN_ID}:2"},
                           headers=headers("POST", path))

    assert response.status_code == 400
    assert response.json()["detail"] == "Replay requires an existing conversation ID"


@pytest.mark.asyncio
@pytest.mark.parametrize(("conversation_id", "failure"), [
    (None, HTTPException(409, detail={"code": "AGENTOS_RUN_ALREADY_ACTIVE"})),
    (42, RuntimeUpstreamError(409, b"conflict", {"X-Stream-Status": "conflict"})),
])
async def test_preparation_conflict_preserves_legacy_stream_and_request_headers(mocker, conversation_id, failure):
    manager = SimpleNamespace(prepare_northbound_chat=AsyncMock(side_effect=failure))
    mocker.patch.object(northbound_ingress, "prepare_northbound_chat", manager.prepare_northbound_chat)
    start = mocker.patch.object(northbound_ingress, "open_staged_conversation")
    request = NorthboundChatPreparation(chat=NorthboundChatRequest(
        agent_name="agent", query="hello", conversation_id=conversation_id,
    ))

    response = await northbound_ingress.run_northbound_chat(request, ACTOR, "trace", None)

    assert response.headers["X-Stream-Status"] == "conflict"
    assert response.headers["X-Request-Id"] == "trace"
    assert response.headers.get("conversation_id") == (str(conversation_id) if conversation_id else None)
    assert '"type": "error"' in "".join([frame async for frame in response.body_iterator])
    start.assert_not_awaited()


@pytest.mark.asyncio
async def test_claim_receipt_returns_without_running_or_releasing_reservation(mocker):
    receipt = JSONResponse({"status": "pending"}, status_code=202)
    manager = SimpleNamespace(prepare_northbound_chat=AsyncMock(return_value=receipt))
    record = mocker.patch.object(northbound_ingress, "_record")
    mocker.patch.object(northbound_ingress, "prepare_northbound_chat", manager.prepare_northbound_chat)
    start = mocker.patch.object(northbound_ingress, "open_staged_conversation")
    request = NorthboundChatPreparation(chat=NorthboundChatRequest(agent_name="agent", query="hello"))

    response = await northbound_ingress.run_northbound_chat(request, ACTOR, "trace", 17)

    assert response is receipt
    assert response.headers["X-Request-Id"] == "trace"
    start.assert_not_awaited()
    record.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("conflict", [True, False])
async def test_created_chat_announces_only_once_and_audit_errors_do_not_break_protocol(mocker, conflict):
    staged = mocker.Mock(snapshot=REFERENCE, created=True)
    staged.model_copy.return_value = sentinel.admission
    manager = SimpleNamespace(
        prepare_northbound_chat=AsyncMock(return_value=SimpleNamespace(conversation=staged, reservation_key="held")),
    )
    mocker.patch.object(northbound_ingress, "prepare_northbound_chat", manager.prepare_northbound_chat)
    write = mocker.patch.object(northbound_ingress, "run_blocking", side_effect=RuntimeError("audit unavailable"))
    async def frames():
        yield b'data: {"type":"text","content":"answer"}\n\n'

    start = mocker.patch.object(northbound_ingress, "open_staged_conversation", return_value=StreamingResponse(frames()),
                                 side_effect=HTTPException(409, detail={"code": "AGENTOS_RUN_ALREADY_ACTIVE"})
                                 if conflict else None)
    request = NorthboundChatPreparation(chat=NorthboundChatRequest(agent_name="agent", query="hello"))

    response = await northbound_ingress.run_northbound_chat(request, ACTOR, "trace", 17)

    assert response.headers["conversation_id"] == "42"
    staged.model_copy.assert_called_once_with(update={"created": False})
    start.assert_awaited_once_with(sentinel.admission, ACTOR,
                                   include_journal_controls=False, complete_answer=True)
    chunks = [part.decode() if isinstance(part, bytes) else part async for part in response.body_iterator]
    assert sum("conversation_created" in part for part in chunks) == 1
    assert write.await_args.kwargs["related_id"] == 42


@pytest.mark.asyncio
async def test_stop_no_active_run_does_not_poll_or_record_without_token(mocker):
    mocker.patch.object(northbound_ingress, "_pending_turn", return_value=None)
    record = mocker.patch.object(northbound_ingress, "_record")
    active = mocker.patch.object(northbound_ingress, "find_active", return_value=AgentActiveRun(run_id=None))
    stop = mocker.patch.object(northbound_ingress, "stop_run")

    outcome = await northbound_ingress.stop_northbound_chat(42, ACTOR, "trace", None, None)

    assert outcome["data"] == 42
    assert "no running agent" in outcome["message"]
    active.assert_awaited_once_with(CompatibilityStop(conversation_id=42), ACTOR)
    stop.assert_not_awaited()
    record.assert_not_awaited()


@pytest.mark.asyncio
async def test_stop_deadline_maps_to_pollable_conflict(mocker):
    mocker.patch.object(northbound_ingress, "_STOP_WAIT_SECONDS", 0)
    mocker.patch.object(northbound_ingress, "find_active", return_value=AgentActiveRun(run_id=RUN_ID))
    reconcile = mocker.patch.object(northbound_ingress, "reconcile_turn")

    with pytest.raises(NorthboundStopInProgressError):
        await northbound_ingress._wait_for_stop(REFERENCE, ACTOR)

    reconcile.assert_not_awaited()



@pytest.mark.asyncio
async def test_stop_does_not_reconcile_replacement_generation(mocker):
    replacement = SimpleNamespace(reference=REFERENCE.model_copy(update={"run_id": "b" * 32}))
    mocker.patch.object(northbound_ingress, "find_active", return_value=AgentActiveRun(run_id=replacement.reference.run_id))
    mocker.patch.object(northbound_ingress, "_pending_turn", return_value=replacement)
    reconcile = mocker.patch.object(northbound_ingress, "reconcile_turn")

    await northbound_ingress._wait_for_stop(REFERENCE, ACTOR)

    reconcile.assert_not_awaited()


def test_northbound_client_idempotency_keys_are_scoped_to_the_caller():
    from runtime.agentos.northbound.preparation import _reservation_key

    payload = NorthboundChatPreparation(
        chat=NorthboundChatRequest(agent_name="agent", query="hello"), idempotency_key="submitted",
    )
    original = _reservation_key(payload, ACTOR, 7)
    assert _reservation_key(payload, ACTOR, 7) == original
    assert _reservation_key(payload, ServicePrincipal(ACTOR.user_id, "other-tenant"), 7) != original
    assert _reservation_key(payload, ServicePrincipal("another-user", ACTOR.tenant_id), 7) != original


@pytest.mark.asyncio
async def test_runtime_idempotency_ttl_reads_changed_snapshot(mocker):
    from runtime.agentos.northbound import preparation as northbound_preparation

    values = {"NORTHBOUND_IDEMPOTENCY_TTL_SECONDS": 600}
    snapshot = SimpleNamespace(get=lambda key: values[key])
    mocker.patch.object(
        northbound_preparation,
        "get_config_snapshot",
        lambda: snapshot,
    )
    state = SimpleNamespace(
        enabled=True,
        acquire_idempotency_async=AsyncMock(return_value=True),
    )
    mocker.patch.object(northbound_preparation, "runtime_state_service", state)

    await northbound_preparation._reserve("ttl-hot-1")
    values["NORTHBOUND_IDEMPOTENCY_TTL_SECONDS"] = 1200
    await northbound_preparation._reserve("ttl-hot-2")

    assert [
        awaited.args for awaited in state.acquire_idempotency_async.await_args_list
    ] == [
        ("ttl-hot-1", 600),
        ("ttl-hot-2", 1200),
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("accepted", [True, False])
async def test_local_audit_releases_redis_reservation_and_counts_only_accepted_usage(mocker, accepted):
    import asyncio
    from runtime.agentos.northbound import preparation as northbound_preparation

    release = AsyncMock()
    state = SimpleNamespace(enabled=True, release_idempotency_async=release)
    mocker.patch.object(northbound_preparation, "runtime_state_service", state)
    pause = AsyncMock()
    mocker.patch.object(northbound_preparation, "asyncio", SimpleNamespace(sleep=pause))
    writer = mocker.patch.object(northbound_ingress, "run_blocking")
    audit = NorthboundChatAudit(operation="run_chat", conversation_id=42, token_id=17,
                              metadata={"source": "suite"}, accepted=accepted, reservation_key="scope")

    await northbound_ingress._record(audit, ACTOR)
    await asyncio.sleep(0)

    pause.assert_awaited_once_with(3)
    release.assert_awaited_once_with("scope")
    if accepted:
        writer.assert_awaited_once_with(
            "northbound-chat-audit", northbound_ingress.log_token_usage, token_id=17,
            call_function_name="run_chat", related_id=42, created_by="actor", metadata={"source": "suite"},
            lane="control-io", owner="runtime",
        )
    else:
        writer.assert_not_awaited()
