# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.responses import JSONResponse

from contracts.agent import AgentRequest
from contracts.agentos import ManagementOperation, PreparedAgentRun, PreparedConversationIngress
from contracts.constants import environment
from contracts.northbound_chat import NorthboundChatPreparation, NorthboundChatRequest, NorthboundPreparedChat
from infrastructure.agentos_identity import ServicePrincipal, sign_call
from management.api.agent import northbound_ingress

ACTOR = ServicePrincipal("user", "tenant")
OPERATION = ManagementOperation.PREPARE_NORTHBOUND_CHAT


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
