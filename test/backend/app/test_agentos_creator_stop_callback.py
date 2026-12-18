# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agentos.protocol import CreatorRunStop, ManagementOperation
from contracts.constants import environment
from agentos.identity import ServicePrincipal
from permission.identity.agentos import sign_call
from management.api.agent.creator import stop_callback as creator_stop_callback
from management.services.conversation.creator import runtime as creator_runtime

OPERATION = ManagementOperation.CREATOR_RUN_STOP
GENERATION = "b" * 32
BODY = CreatorRunStop(conversation_id=42, generation=GENERATION).model_dump_json().encode()
ACTOR = ServicePrincipal("user", "tenant")


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(environment, "JWT_SECRET", "creator-stop-callback-fixture-secret")
    app = FastAPI()
    app.include_router(creator_stop_callback.router)
    return TestClient(app)


@pytest.mark.parametrize("owned", [False, True])
def test_callback_checks_scope_before_canceling(client, monkeypatch, owned):
    check_owner = AsyncMock(return_value=owned)
    stop = AsyncMock(return_value=True)
    monkeypatch.setattr(creator_runtime, "run_blocking", check_owner)
    monkeypatch.setattr(creator_runtime, "stop_creator", stop)
    token = sign_call(OPERATION, BODY, ACTOR)

    response = client.post(OPERATION.value, content=BODY, headers={"Authorization": f"Bearer {token}"})

    check_owner.assert_awaited_once_with(
        "creator-stop-owner", creator_runtime.conversation_belongs_to, 42,
        user_id="user", tenant_id="tenant", lane="control-io", owner="management",
    )
    if owned:
        assert response.status_code == 200
        assert response.json() == {"cancellation_requested": True}
        stop.assert_awaited_once_with(42, "user", GENERATION)
    else:
        assert response.status_code == 404
        stop.assert_not_awaited()


def test_callback_rejects_body_signed_for_another_request(client, monkeypatch):
    check_owner = AsyncMock()
    monkeypatch.setattr(creator_runtime, "run_blocking", check_owner)
    token = sign_call(OPERATION, BODY, ACTOR)

    response = client.post(
        OPERATION.value, content=BODY.replace(b"42", b"43"), headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 401
    check_owner.assert_not_awaited()
