# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from types import SimpleNamespace
from unittest.mock import AsyncMock, sentinel
from uuid import UUID

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from starlette.responses import JSONResponse, StreamingResponse

from contracts.agentos import (
    AgentActiveRun,
    AgentResume,
    AgentRunReference,
    AgentStop,
    CompatibilityStop,
)
from contracts.constants import environment
from contracts.errors.exceptions import (
    NorthboundStopInProgressError, RuntimeServiceTimeoutError, RuntimeServiceUnavailableError, RuntimeUpstreamError,
)
from contracts.northbound_chat import NorthboundChatPreparation, NorthboundChatRequest
from gateway.identity.downstream import IDENTITY_HEADER, sign_identity
from gateway.identity.middleware import GatewayIdentityMiddleware
from infrastructure.agentos_identity import ServicePrincipal
from runtime.agentos import northbound_ingress
from runtime.api import northbound_chat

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
async def test_replay_is_local_and_only_calls_management_for_rate_policy(monkeypatch):
    manager = SimpleNamespace(authorize_northbound_replay=AsyncMock(), prepare_northbound_chat=AsyncMock())
    replay = AsyncMock(return_value=JSONResponse({"replayed": True}))
    monkeypatch.setattr(northbound_ingress, "_management_client", lambda: manager)
    monkeypatch.setattr(northbound_ingress, "resume_conversation", replay)
    request = NorthboundChatPreparation(chat=NorthboundChatRequest(
        agent_name="agent", query="", conversation_id=42, replay_cursor=f"{RUN_ID}:2",
    ))

    response = await northbound_ingress.run_northbound_chat(request, ACTOR, "request-123", 17)

    assert response.headers["conversation_id"] == "42"
    assert response.headers["x-request-id"] == "request-123"
    manager.authorize_northbound_replay.assert_awaited_once_with("actor", "tenant")
    manager.prepare_northbound_chat.assert_not_awaited()
    replay.assert_awaited_once_with(AgentResume(conversation_id=42, run_id=RUN_ID, after_event_id=f"{RUN_ID}:2"), ACTOR)


@pytest.mark.asyncio
async def test_runtime_stops_pending_run_and_confirms_management_reservations(monkeypatch):
    manager = SimpleNamespace(
        lookup_northbound_stop=AsyncMock(return_value=AgentActiveRun(run_id=RUN_ID)),
        reconcile_northbound_stop=AsyncMock(return_value=AgentActiveRun(run_id=None)),
        record_northbound_chat=AsyncMock(),
    )
    find = AsyncMock(return_value=AgentActiveRun(run_id=None))
    stop = AsyncMock(return_value=SimpleNamespace(cancellation_requested=True))
    monkeypatch.setattr(northbound_ingress, "_management_client", lambda: manager)
    monkeypatch.setattr(northbound_ingress, "find_active", find)
    monkeypatch.setattr(northbound_ingress, "stop_run", stop)

    result = await northbound_ingress.stop_northbound_chat(42, ACTOR, "request-123", 17, {"source": "suite"})

    assert result == {
        "message": "successfully stopped agent run for user_id actor, run_id 42",
        "data": 42, "requestId": "request-123",
    }
    manager.lookup_northbound_stop.assert_awaited_once_with(CompatibilityStop(conversation_id=42), "actor", "tenant")
    stop.assert_awaited_once_with(AgentStop(conversation_id=42, run_id=RUN_ID, prevent_start=True), ACTOR)
    manager.reconcile_northbound_stop.assert_awaited_once_with(REFERENCE, "actor", "tenant")
    assert manager.record_northbound_chat.await_args.args[0].metadata == {"source": "suite"}


@pytest.mark.asyncio
@pytest.mark.parametrize(("mode", "cursor"), [("complete", False), ("delta", True)])
async def test_prepared_run_preserves_stream_mode_and_releases_reservation(monkeypatch, mode, cursor):
    staged = SimpleNamespace(snapshot=REFERENCE, created=False)
    manager = SimpleNamespace(
        prepare_northbound_chat=AsyncMock(return_value=SimpleNamespace(conversation=staged, reservation_key="reserved")),
        record_northbound_chat=AsyncMock(),
    )
    run = AsyncMock(return_value=JSONResponse({"accepted": True}))
    monkeypatch.setattr(northbound_ingress, "_management_client", lambda: manager)
    monkeypatch.setattr(northbound_ingress, "open_staged_conversation", run)
    request = NorthboundChatPreparation(chat=NorthboundChatRequest(
        agent_name="agent", query="hello", final_answer_mode=mode, stream_cursor=cursor, meta_data={"trace": "test"},
    ))

    response = await northbound_ingress.run_northbound_chat(request, ACTOR, "request-123", 17)

    assert response.headers["x-request-id"] == "request-123"
    assert response.headers["conversation_id"] == "42"
    run.assert_awaited_once_with(staged, ACTOR, manager, include_journal_controls=cursor, complete_answer=mode == "complete")
    audit, user_id, tenant_id = manager.record_northbound_chat.await_args.args
    assert (audit.operation, audit.reservation_key, audit.metadata, audit.accepted, audit.token_id) == (
        "run_chat", "reserved", {"trace": "test"}, True, 17,
    )
    assert (user_id, tenant_id) == ("actor", "tenant")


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
    mocker.patch.object(northbound_ingress, "_management_client", return_value=manager)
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
    manager = SimpleNamespace(prepare_northbound_chat=AsyncMock(return_value=receipt), record_northbound_chat=AsyncMock())
    mocker.patch.object(northbound_ingress, "_management_client", return_value=manager)
    start = mocker.patch.object(northbound_ingress, "open_staged_conversation")
    request = NorthboundChatPreparation(chat=NorthboundChatRequest(agent_name="agent", query="hello"))

    response = await northbound_ingress.run_northbound_chat(request, ACTOR, "trace", 17)

    assert response is receipt
    assert response.headers["X-Request-Id"] == "trace"
    start.assert_not_awaited()
    manager.record_northbound_chat.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("conflict", [True, False])
async def test_created_chat_announces_only_once_and_audit_errors_do_not_break_protocol(mocker, conflict):
    staged = mocker.Mock(snapshot=REFERENCE, created=True)
    staged.model_copy.return_value = sentinel.admission
    manager = SimpleNamespace(
        prepare_northbound_chat=AsyncMock(return_value=SimpleNamespace(conversation=staged, reservation_key="held")),
        record_northbound_chat=AsyncMock(side_effect=RuntimeServiceUnavailableError("audit unavailable")),
    )
    mocker.patch.object(northbound_ingress, "_management_client", return_value=manager)
    async def frames():
        yield b'data: {"type":"text","content":"answer"}\n\n'

    start = mocker.patch.object(northbound_ingress, "open_staged_conversation", return_value=StreamingResponse(frames()),
                                 side_effect=HTTPException(409, detail={"code": "AGENTOS_RUN_ALREADY_ACTIVE"})
                                 if conflict else None)
    request = NorthboundChatPreparation(chat=NorthboundChatRequest(agent_name="agent", query="hello"))

    response = await northbound_ingress.run_northbound_chat(request, ACTOR, "trace", 17)

    assert response.headers["conversation_id"] == "42"
    staged.model_copy.assert_called_once_with(update={"created": False})
    start.assert_awaited_once_with(sentinel.admission, ACTOR, manager,
                                   include_journal_controls=False, complete_answer=True)
    chunks = [part.decode() if isinstance(part, bytes) else part async for part in response.body_iterator]
    assert sum("conversation_created" in part for part in chunks) == 1
    assert manager.record_northbound_chat.await_args.args[0].reservation_key == "held"


@pytest.mark.asyncio
async def test_stop_no_active_run_does_not_poll_or_record_without_token(mocker):
    manager = SimpleNamespace(
        lookup_northbound_stop=AsyncMock(return_value=AgentActiveRun(run_id=None)),
        record_northbound_chat=AsyncMock(),
    )
    mocker.patch.object(northbound_ingress, "_management_client", return_value=manager)
    active = mocker.patch.object(northbound_ingress, "find_active", return_value=AgentActiveRun(run_id=None))
    stop = mocker.patch.object(northbound_ingress, "stop_run")

    outcome = await northbound_ingress.stop_northbound_chat(42, ACTOR, "trace", None, None)

    assert outcome["data"] == 42
    assert "no running agent" in outcome["message"]
    active.assert_awaited_once_with(CompatibilityStop(conversation_id=42), ACTOR)
    stop.assert_not_awaited()
    manager.record_northbound_chat.assert_not_awaited()


@pytest.mark.asyncio
async def test_stop_deadline_maps_to_pollable_conflict(mocker):
    mocker.patch.object(northbound_ingress, "_STOP_WAIT_SECONDS", 0)
    mocker.patch.object(northbound_ingress, "find_active", return_value=AgentActiveRun(run_id=RUN_ID))
    manager = SimpleNamespace(reconcile_northbound_stop=AsyncMock())

    with pytest.raises(NorthboundStopInProgressError):
        await northbound_ingress._wait_for_stop(manager, REFERENCE, ACTOR)

    manager.reconcile_northbound_stop.assert_not_awaited()
