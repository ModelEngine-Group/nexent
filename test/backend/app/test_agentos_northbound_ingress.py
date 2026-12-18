# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from types import SimpleNamespace
from unittest.mock import AsyncMock, sentinel

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.responses import JSONResponse

from contracts.agent.requests import AgentRequest
from agentos.protocol import (
    AgentRunReference, CompatibilityStop, ManagementOperation, PreparedAgentRun, PreparedConversationIngress, RunSpecModel,
)
from contracts.constants import environment
from contracts.errors.exceptions import LimitExceededError
from agentos.northbound.chat import NorthboundChatAudit, NorthboundChatPreparation, NorthboundChatRequest, NorthboundPreparedChat
from agentos.identity import ServicePrincipal
from permission.identity.agentos import sign_call
from management.api.agent.ingress import northbound as northbound_ingress

ACTOR = ServicePrincipal("user", "tenant")
OPERATION = ManagementOperation.PREPARE_NORTHBOUND_CHAT


def post(client, operation, payload):
    body = payload.model_dump_json().encode()
    return client.post(operation.value, content=body,
                       headers={"Authorization": f"Bearer {sign_call(operation, body, ACTOR)}"})


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(environment, "JWT_SECRET", "northbound-handoff-test")
    app = FastAPI()
    app.include_router(northbound_ingress.router)
    return TestClient(app)


def test_signed_northbound_preparation_preserves_scope_and_metadata(client, monkeypatch):
    metadata = {"owner": "team"}
    incoming = NorthboundChatPreparation(
        chat=NorthboundChatRequest(agent_name="Agent", query="hello", metadata=metadata, stream_cursor=True),
        idempotency_key="request-1",
    )
    request = AgentRequest(agent_id=7, conversation_id=42, query="hello", metadata=metadata, stream_cursor=True)
    snapshot = PreparedAgentRun.model_validate({
        "run_id": "a" * 32, "conversation_id": 42, "mode": "nexent", "input": {"query": "hello"},
        "language": "zh", "resource": {
            "agent_id": 7, "version_no": 1, "name": "agent", "description": "test",
            "prompt_templates": {"system_prompt": "Answer"},
        }, "models": {"llm": {"model_id": 11, "alias": "demo", "revision": "1"}},
    })
    stage_result = PreparedConversationIngress(snapshot=snapshot, created=True, opening_events=[])
    prepare = AsyncMock(return_value=(request, True, "reservation"))
    stage = AsyncMock(return_value=JSONResponse(stage_result.model_dump(mode="json")))
    monkeypatch.setattr(northbound_ingress.northbound, "prepare_streaming_chat", prepare)
    monkeypatch.setattr(northbound_ingress, "stage_authorized_conversation", stage)

    body = incoming.model_dump_json().encode()
    token = sign_call(OPERATION, body, ACTOR)
    assert client.post(OPERATION.value, content=body).status_code == 401
    result = client.post(OPERATION.value, content=body, headers={"Authorization": f"Bearer {token}"})

    assert result.status_code == 200
    staged = NorthboundPreparedChat.model_validate_json(result.content)
    assert (staged.conversation.snapshot.run_id, staged.reservation_key) == (snapshot.run_id, "reservation")
    prepare.assert_awaited_once()
    context, conversation, name, query = prepare.await_args.args
    assert (context.user_id, context.tenant_id, conversation, name, query) == ("user", "tenant", None, "Agent", "hello")
    assert prepare.await_args.kwargs["metadata"] == metadata
    assert prepare.await_args.kwargs["idempotency_key"] == "request-1"
    assert stage.await_args.args[1:] == (request, ACTOR)
    assert stage.await_args.kwargs == {"northbound": True, "created": True}


@pytest.mark.parametrize(("error", "cursor", "status"), [
    (LimitExceededError("limit"), None, 429),
    (PermissionError("restricted"), None, 403),
    (ValueError("unknown agent"), None, 400),
    (None, "cursor", 422),
])
def test_preparation_rejects_before_staging(client, mocker, error, cursor, status):
    prepare = mocker.patch.object(northbound_ingress.northbound, "prepare_streaming_chat", side_effect=error)
    stage = mocker.patch.object(northbound_ingress, "stage_authorized_conversation")

    result = post(client, OPERATION, NorthboundChatPreparation(
        chat=NorthboundChatRequest(agent_name="Agent", query="hello", replay_cursor=cursor),
    ))

    assert result.status_code == status
    assert prepare.await_count == int(cursor is None)
    stage.assert_not_awaited()


def test_conflicted_staging_returns_claim_response_and_releases_reservation(client, mocker):
    request = AgentRequest(query="hello", agent_id=7, conversation_id=42)
    mocker.patch.object(northbound_ingress.northbound, "prepare_streaming_chat",
                        return_value=(request, False, "reserved"))
    mocker.patch.object(northbound_ingress, "stage_authorized_conversation",
                        return_value=JSONResponse({"status": "pending"}, status_code=202))
    release = mocker.patch.object(northbound_ingress.northbound, "_release_idempotency_after_delay")

    result = post(client, OPERATION, NorthboundChatPreparation(
        chat=NorthboundChatRequest(agent_name="Agent", query="hello"),
    ))

    assert result.status_code == 202
    assert result.json() == {"status": "pending"}
    release.assert_awaited_once_with("reserved")


@pytest.mark.parametrize("limited", [False, True])
def test_replay_rate_limit_is_charged_to_signed_tenant(client, mocker, limited):
    rate = mocker.patch.object(northbound_ingress.northbound, "check_and_consume_rate_limit",
                               side_effect=LimitExceededError("limit") if limited else None)
    result = post(client, ManagementOperation.NORTHBOUND_CHAT_RATE, RunSpecModel())

    assert result.status_code == (429 if limited else 200)
    rate.assert_awaited_once_with(ACTOR.tenant_id)


@pytest.mark.parametrize(("accepted", "log_error"), [(False, False), (True, False), (True, True)])
def test_audit_releases_reservation_and_tolerates_usage_log_failure(client, mocker, accepted, log_error):
    release = mocker.patch.object(northbound_ingress.northbound, "_release_idempotency_after_delay")
    record = mocker.patch.object(northbound_ingress.northbound, "log_token_usage",
                                 side_effect=RuntimeError("database") if log_error else None)
    payload = NorthboundChatAudit(operation="run_chat", conversation_id=42, token_id=4,
                                 metadata={"team": "demo"}, reservation_key="reserved", accepted=accepted)

    result = post(client, ManagementOperation.NORTHBOUND_CHAT_AUDIT, payload)

    assert result.status_code == 200
    release.assert_awaited_once_with("reserved")
    if accepted:
        record.assert_called_once_with(token_id=4, call_function_name="run_chat", related_id=42,
                                       created_by=ACTOR.user_id, metadata={"team": "demo"})
    else:
        record.assert_not_called()


def test_stop_lookup_and_reconcile_refresh_only_the_matched_generation(client, mocker):
    reference = AgentRunReference(conversation_id=42, run_id="a" * 32)
    pending = SimpleNamespace(reference=reference)
    find = mocker.patch.object(northbound_ingress.prepared_turn, "find_pending_turn",
                              side_effect=[pending, pending, None])
    reconcile = mocker.patch.object(northbound_ingress.prepared_turn, "reconcile_turn")
    mocker.patch.object(northbound_ingress, "_agentos_client", return_value=sentinel.service)

    lookup = post(client, ManagementOperation.LOOKUP_NORTHBOUND_STOP, CompatibilityStop(conversation_id=42))
    outcome = post(client, ManagementOperation.RECONCILE_NORTHBOUND_STOP, reference)

    assert lookup.status_code == outcome.status_code == 200
    assert lookup.json() == {"run_id": reference.run_id}
    assert outcome.json() == {"run_id": None}
    assert find.await_args_list == [mocker.call(42, ACTOR.user_id, ACTOR.tenant_id)] * 3
    reconcile.assert_awaited_once_with(pending, sentinel.service)
