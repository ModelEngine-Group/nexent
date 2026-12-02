# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.responses import JSONResponse

from contracts.agentos import (
    AgentActiveRun,
    AgentResume,
    AgentRunReference,
    AgentStop,
    CompatibilityStop,
)
from contracts.constants import environment
from contracts.errors.exceptions import NorthboundStopInProgressError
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
