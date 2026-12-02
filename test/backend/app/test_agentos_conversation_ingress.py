# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.responses import JSONResponse

from contracts.agentos import (
    AgentRunReference,
    CompatibilityConversationRun,
    ManagementOperation,
    PreparedAgentRun,
    PreparedConversationIngress,
)
from contracts.constants import environment
from infrastructure.agentos_identity import ServicePrincipal, sign_call
from infrastructure.rdb.agent_admission import AdmissionScopeError
from management.api.agent import conversation_ingress

ACTOR = ServicePrincipal("owner", "tenant")
REFERENCE = AgentRunReference(conversation_id=42, run_id="a" * 32)
PAYLOAD = CompatibilityConversationRun(request={"query": "hello", "agent_id": 7}, idempotency_key="once")
SNAPSHOT = PreparedAgentRun.model_validate({
    **REFERENCE.model_dump(), "mode": "nexent", "input": {"query": "hello"}, "language": "en",
    "resource": {"agent_id": 7, "version_no": 2, "name": "agent", "description": "test",
                 "prompt_templates": {"system_prompt": "Answer"}},
    "models": {"llm": {"model_id": 11, "alias": "demo", "revision": "revision"}},
})


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(environment, "JWT_SECRET", "conversation-ingress-fixture")
    app = FastAPI()
    app.include_router(conversation_ingress.router)
    return TestClient(app)


def post(client, operation, payload, *, signer=ACTOR, signed_operation=None):
    body = payload.model_dump_json().encode()
    token = sign_call(signed_operation or operation, body, signer)
    return client.post(operation.value, content=body, headers={"Authorization": f"Bearer {token}"})


def test_signed_prepare_returns_snapshot_without_starting_runtime(client, monkeypatch):
    runtime_client = SimpleNamespace(find_active_run=AsyncMock(), start_prepared_run=AsyncMock())

    async def claim(payload, user_id, tenant_id, dispatch, *, include_claim_headers):
        assert (user_id, tenant_id, include_claim_headers) == (ACTOR.user_id, ACTOR.tenant_id, True)
        return await dispatch(payload.model_copy(update={"claimed_run_id": REFERENCE.run_id}), user_id, tenant_id)

    stage = AsyncMock(return_value=SimpleNamespace(
        snapshot=SNAPSHOT, created=True, workbench=None, knowledge=None,
    ))
    monkeypatch.setattr(conversation_ingress, "_agentos_client", lambda: runtime_client)
    monkeypatch.setattr(conversation_ingress, "submit_conversation", claim)
    monkeypatch.setattr(conversation_ingress.prepared_turn, "stage_conversation_turn", stage)

    response = post(client, ManagementOperation.PREPARE_CONVERSATION, PAYLOAD)

    assert response.status_code == 200
    result = PreparedConversationIngress.model_validate_json(response.content)
    assert (result.snapshot.run_id, result.snapshot.conversation_id, result.created) == (REFERENCE.run_id, 42, True)
    assert response.headers["cache-control"] == "no-store"
    assert stage.await_args.args[0].claimed_run_id == REFERENCE.run_id
    assert stage.await_args.args[2:] == (ACTOR.user_id, ACTOR.tenant_id)
    assert stage.await_args.kwargs["find_active_run"] is runtime_client.find_active_run
    runtime_client.start_prepared_run.assert_not_awaited()


def test_prepare_preserves_duplicate_claim_response(client, monkeypatch):
    duplicate = JSONResponse({"run_id": REFERENCE.run_id, "status": "pending"}, status_code=202,
                             headers={"Retry-After": "1"})
    claim = AsyncMock(return_value=duplicate)
    monkeypatch.setattr(conversation_ingress, "submit_conversation", claim)

    response = post(client, ManagementOperation.PREPARE_CONVERSATION, PAYLOAD)

    assert response.status_code == 202
    assert response.json()["run_id"] == REFERENCE.run_id
    assert response.headers["retry-after"] == "1"


@pytest.mark.parametrize(
    "payload",
    [PAYLOAD.model_copy(update={"resume": True}), PAYLOAD.model_copy(update={"claimed_run_id": REFERENCE.run_id})],
)
def test_prepare_rejects_requests_outside_the_new_turn_boundary(client, monkeypatch, payload):
    claim = AsyncMock()
    monkeypatch.setattr(conversation_ingress, "submit_conversation", claim)

    assert post(client, ManagementOperation.PREPARE_CONVERSATION, payload).status_code == 422

    claim.assert_not_awaited()


@pytest.mark.parametrize("owns", [False, True])
def test_confirm_is_bound_to_reference_and_signed_actor(client, monkeypatch, owns):
    turn = SimpleNamespace(reference=REFERENCE)
    lookup = AsyncMock(return_value=turn) if owns else AsyncMock(side_effect=AdmissionScopeError)
    confirm = AsyncMock(return_value=turn)
    monkeypatch.setattr(conversation_ingress, "run_blocking", lookup)
    monkeypatch.setattr(conversation_ingress, "_agentos_client", lambda: None)
    monkeypatch.setattr(conversation_ingress.prepared_turn, "confirm_conversation_turn", confirm)

    response = post(client, ManagementOperation.CONFIRM_CONVERSATION, REFERENCE)

    lookup.assert_awaited_once_with(
        "agentos-prepared-turn", conversation_ingress.prepared_turn.store.read_prepared_turn,
        REFERENCE, ACTOR.user_id, ACTOR.tenant_id, lane="control-io", owner="management",
    )
    if owns:
        assert response.status_code == 200
        assert response.json() == REFERENCE.model_dump()
        confirm.assert_awaited_once_with(turn, None)
    else:
        assert response.status_code == 404
        confirm.assert_not_awaited()


def test_confirm_rejects_a_signature_for_a_different_operation(client, monkeypatch):
    lookup = AsyncMock()
    monkeypatch.setattr(conversation_ingress, "run_blocking", lookup)

    response = post(
        client, ManagementOperation.CONFIRM_CONVERSATION, REFERENCE,
        signed_operation=ManagementOperation.PREPARE_CONVERSATION,
    )

    assert response.status_code == 401
    lookup.assert_not_awaited()


@pytest.mark.parametrize(("turn_state", "status"), [("confirmed", 200), ("settled", 200), ("staged", 409)])
def test_projection_only_processes_a_confirmed_turn(client, monkeypatch, turn_state, status):
    turn = (
        None if turn_state == "settled"
        else SimpleNamespace(reference=REFERENCE, assistant_message_id=19 if turn_state == "confirmed" else None)
    )
    lookup = AsyncMock(return_value=turn)
    project = AsyncMock()
    monkeypatch.setattr(conversation_ingress, "run_blocking", lookup)
    monkeypatch.setattr(conversation_ingress, "_agentos_client", lambda: None)
    monkeypatch.setattr(conversation_ingress.prepared_turn, "finish_conversation_projection", project)

    response = post(client, ManagementOperation.PROJECT_CONVERSATION, REFERENCE)

    assert response.status_code == status
    if turn_state == "confirmed":
        project.assert_awaited_once_with(turn, None)
    else:
        project.assert_not_awaited()
